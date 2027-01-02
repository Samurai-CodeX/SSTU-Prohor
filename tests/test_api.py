"""Optional HTTP integration checks using the project's temporary SQLite fixture."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec

from tests.isolated_db import IsolatedDBTestCase

if not find_spec("fastapi") or not (find_spec("httpx") or find_spec("httpx2")):
    raise unittest.SkipTest("Optional API test dependencies are not installed")

from fastapi.testclient import TestClient
from sqlalchemy import text

import database
import department_service
from app.main import app
from teacher_auth import (
    AuthorizationError, TeacherAuthManager, get_active_account, require_admin,
    set_active_account,
)

ROOT = "/api/v1"


class TestAPI(IsolatedDBTestCase):
    def setUp(self):
        super().setUp()
        self.auth = TeacherAuthManager(self.db_path)
        self.admin = self.auth.setup_first_admin("ADM", "Admin", "admin@test.com", "Admin1234")
        self.teacher = self.auth.register("T1", "Teacher", "teacher@test.com", "Teacher123")
        self.client = self.enterContext(TestClient(app))
        self.admin_header = self.login("ADM", "Admin1234")
        self.teacher_header = self.login("T1", "Teacher123")

    def tearDown(self):
        self.auth.close()
        super().tearDown()

    def login(self, identifier, password):
        res = self.client.post(ROOT + "/auth/login", json=dict(identifier=identifier, password=password))
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.headers["cache-control"], "no-store")
        return {"Authorization": "Bearer " + res.json()["access_token"]}

    def create(self, path, **data):
        res = self.client.post(ROOT + path, headers=self.admin_header, json=data)
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()["id"]

    def test_homepage_and_local_assets(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("SSTU Prohor API", response.text)
        for path in ("/docs", "/redoc", "/openapi.json", "/health", "/logo.svg"):
            self.assertIn(f'"{path}"', response.text)
            self.assertEqual(self.client.get(path).status_code, 200)
        self.assertNotIn("/", self.client.get("/openapi.json").json()["paths"])

    def test_session_and_validation(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        self.assertIn(ROOT + "/routines", self.client.get("/openapi.json").json()["paths"])
        for data, status in [({"password": "private"}, 422),
                             ({"identifier": "ADM", "password": "private"}, 401)]:
            res = self.client.post(ROOT + "/auth/login", json=data)
            self.assertEqual(res.status_code, status)
            self.assertNotIn("private", res.text)
        path = ROOT + "/auth/me"
        self.assertEqual(self.client.get(path).status_code, 401)
        res = self.client.get(path, headers=self.teacher_header)
        self.assertEqual(set(res.json()), {"id", "name", "teacher_code", "teacher_id", "role"})
        self.assertEqual(res.json()["role"], "Teacher")
        self.assertEqual(self.client.post(ROOT + "/auth/logout", headers=self.teacher_header).status_code, 204)
        self.assertEqual(self.client.get(path, headers=self.teacher_header).status_code, 401)
        self.assertIsNone(self.auth.verify_session(self.teacher_header["Authorization"].split()[1]))
        self.assertFalse(self.token_path.exists())

    def test_permissions_are_isolated_from_desktop_and_other_requests(self):
        set_active_account(self.teacher)
        path = ROOT + "/departments"

        def call(index):
            headers = self.teacher_header if index % 2 else self.admin_header
            return self.client.post(path, headers=headers,
                                    json={"name": "Department", "code": f"D{index}"}).status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(call, range(8))), [201, 403] * 4)
        self.assertEqual(len(department_service.get_departments()), 4)
        self.assertIs(get_active_account(), self.teacher)
        with self.assertRaises(AuthorizationError):
            require_admin()
        set_active_account(self.admin)
        for url in ("/departments", "/batches", "/semesters", "/teachers", "/courses",
                    "/rooms", "/offerings", "/routines", "/routines/slots", "/routines/1/entries"):
            self.assertEqual(self.client.get(ROOT + url).status_code, 401)
            self.assertEqual(self.client.get(ROOT + url, headers=self.teacher_header).status_code, 403)
        self.assertEqual(self.client.get(ROOT + "/me/timetable", headers=self.teacher_header).status_code, 403)
        self.auth.deactivate_account(self.teacher.id)
        self.assertEqual(self.client.get(ROOT + "/auth/me", headers=self.teacher_header).status_code, 401)

    def test_desktop_and_api_share_data_and_revision(self):
        set_active_account(self.admin)
        dep = department_service.create_department("Computing", "CSE")
        url = ROOT + "/departments"
        self.assertEqual(self.client.get(url, headers=self.admin_header).json()[0]["id"], dep)

        def revision():
            with database.SessionLocal() as session:
                return session.scalar(text("SELECT revision FROM app_data_revision WHERE id=1"))

        before = revision()
        data = {"name": "Computer Science", "code": "cs"}
        res = self.client.put(f"{url}/{dep}", headers=self.admin_header, json=data)
        self.assertEqual(res.status_code, 204, res.text)
        self.assertEqual(department_service.get_departments()[0].code, "CS")
        self.assertGreater(revision(), before)
        before = revision()
        self.assertEqual(self.client.post(url, headers=self.admin_header, json=data).status_code, 422)
        self.assertEqual(revision(), before)
        self.assertEqual(self.client.delete(f"{url}/{dep}", headers=self.admin_header).status_code, 204)
        self.assertEqual(department_service.get_departments(), [])

    def test_catalog_update_and_delete_respect_references(self):
        dep = self.create("/departments", name="Science", code="SCI")
        records = []

        def add(path, **data):
            key = self.create(path, **data)
            records.append((path, key, data))
            return key

        batch = add("/batches", department_id=dep, name="B1", admission_year=2024,
                    session_start_year=2024)
        sem = add("/semesters", batch_id=batch, year_number=1, semester_in_year=1)
        teacher = add("/teachers", department_id=dep, name="Teacher", code="T2")
        course = add("/courses", department_id=dep, title="Lab", full_code="LAB",
                     course_type="Core Course", course_category="Lab", credits=1.5)
        add("/rooms", building_name="Science", room_name="101", room_type="Lab")
        add("/offerings", semester_id=sem, course_id=course, teacher_id=teacher,
            weekly_sessions=1, consecutive_slots=2)
        blocked = self.client.delete(f"{ROOT}/courses/{course}", headers=self.admin_header)
        self.assertEqual(blocked.status_code, 422)
        for path, key, data in reversed(records):
            with self.subTest(path=path):
                url = f"{ROOT}{path}/{key}"
                res = self.client.put(url, headers=self.admin_header, json=data)
                self.assertEqual(res.status_code, 200 if path == "/offerings" else 204, res.text)
                res = self.client.delete(url, headers=self.admin_header)
                self.assertEqual(res.status_code, 204, res.text)
                self.assertEqual(self.client.get(ROOT + path, headers=self.admin_header).json(), [])

    def test_routine_workflow_and_teacher_visibility(self):
        dep = self.create("/departments", name="Computing", code="CSE")
        batch = self.create("/batches", department_id=dep, name="B1", admission_year=2025,
                            session_start_year=2025)
        sem = self.create("/semesters", batch_id=batch, year_number=1, semester_in_year=1)
        room = self.create("/rooms", department_id=dep, building_name="A", room_name="101",
                           room_type="Classroom")
        plan = self.create("/routines", department_id=dep, semester_id=sem,
                           name="Plan", academic_session="2025-2026")
        path = f"{ROOT}/routines/{plan}"
        for index in (1, 2):
            teacher = self.create("/teachers", department_id=dep, name=f"Teacher {index}", code=f"T{index}")
            course = self.create("/courses", department_id=dep, full_code=f"CSE-{index}",
                                 title=f"Course {index}", credits=3.0, course_type="Core Course",
                                 course_category="Theory")
            offering = self.create("/offerings", semester_id=sem, course_id=course, teacher_id=teacher,
                                   weekly_sessions=1, consecutive_slots=1)
            placement = dict(semester_id=sem, offering_id=offering, room_id=room,
                             day_of_week="Sunday", starting_slot_number=index)
            res = self.client.post(path + "/entries", headers=self.admin_header, json=placement)
            self.assertEqual(res.status_code, 201, res.text)
            self.assertEqual(len(res.json()["entry_ids"]), 1)
        for url in ("/batches", "/semesters", "/teachers", "/courses", "/rooms", "/offerings",
                    "/routines", "/routines/slots"):
            self.assertTrue(self.client.get(ROOT + url, headers=self.admin_header).json())
        self.assertEqual(len(self.client.get(path + "/entries", headers=self.admin_header).json()), 2)
        # The portal backfills unique code matches on startup.
        TeacherAuthManager(self.db_path).close()
        timetable = ROOT + "/me/timetable"
        self.assertEqual(self.client.get(timetable, headers=self.teacher_header).json(), [])
        self.assertEqual(self.client.post(path + "/publish", headers=self.teacher_header).status_code, 403)
        self.assertEqual(self.client.post(path + "/publish", headers=self.admin_header).status_code, 204)
        rows = self.client.get(timetable + "?teacher_id=2", headers=self.teacher_header).json()
        self.assertEqual([row["course_code"] for row in rows], ["CSE-1"])
        self.assertEqual(self.client.post(path + "/entries", headers=self.admin_header,
                                          json=placement).status_code, 422)
        self.assertEqual(self.client.post(path + "/draft", headers=self.admin_header).status_code, 204)
        self.assertEqual(self.client.get(timetable, headers=self.teacher_header).json(), [])
