import io
import pytest
import sys
import os
from datetime import datetime, timedelta
from flask import g

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app import app, create_app
from models import (
    db,
    User,
    Skill,
    Offer,
    Session,
    Enrollment,
    Request,
    RequestUpvote,
    Feedback,
    Lesson,
    Comment,
    Notification,
    Report,
    Certificate,
)



@pytest.fixture
def client():
    test_app = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "RATELIMIT_ENABLED": False,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "SECRET_KEY": "test-secret-key",
    })

    with test_app.app_context():
        db.create_all()
        yield test_app.test_client()
        db.session.remove()
        db.drop_all()


def test_homepage(client):
    response = client.get("/")

    assert response.status_code == 200


def test_404_page(client):
    response = client.get("/this-page-does-not-exist")

    assert response.status_code == 404


def test_registration_is_not_public(client):
    assert client.get("/add-user").status_code == 404
    assert client.post("/add-user").status_code == 404


def test_login(client):
    _create_user("Test Student", "test@example.com")
    db.session.commit()

    response = client.post(
        "/login",
        data={
            "email": "test@example.com",
            "password": "TestPassword123"
        },
        follow_redirects=True
    )

    assert response.status_code == 200


def test_join_session_requires_confirmed_enrollment_and_open_window(client):
    teacher = _create_user("Teacher", "teacher-join@example.com")
    student = _create_user("Student", "student-join@example.com")
    offer, _ = _create_offer(teacher, title="Join Test")
    offer.approval_status = "pending"
    session = Session(
        offer_id=offer.id,
        start_time=datetime.now() + timedelta(minutes=10),
        end_time=datetime.now() + timedelta(hours=1),
        meeting_link="https://example.com/meeting",
    )
    db.session.add(session)
    db.session.commit()

    _login(client, student.email)
    response = client.get(f"/sessions/{session.id}/join")
    assert response.status_code == 403

    enrollment = Enrollment(session_id=session.id, student_id=student.id, status="confirmed")
    db.session.add(enrollment)
    db.session.commit()
    response = client.get(f"/sessions/{session.id}/join")
    assert response.status_code == 302
    assert response.headers["Location"] == f"/offers/{offer.id}"


def test_material_upload_rejects_invalid_type_and_exact_five_mebibytes(client, tmp_path):
    teacher = _create_user("Material Teacher", "material-teacher@example.com")
    _login(client, teacher.email)
    client.application.config["MATERIAL_UPLOAD_FOLDER"] = str(tmp_path)

    fields = {
        "skill_name": "PDF Skills",
        "category": "Technology & Computing",
        "title": "PDF Skills",
        "description": "A useful description",
        "level": "Beginner",
        "format": "live",
        "max_attendees": "10",
        "session_date": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"),
        "start_time": "12:00",
        "end_time": "13:00",
        "meeting_link": "https://meet.google.com/example",
    }
    invalid = client.post(
        "/offers/new",
        data={**fields, "material_file": (io.BytesIO(b"not a pdf"), "notes.exe")},
        content_type="multipart/form-data",
    )
    assert invalid.status_code == 302
    assert list(tmp_path.iterdir()) == []

    just_under_limit = b"%PDF-" + b"x" * (5 * 1024 * 1024 - 6)
    accepted = client.post(
        "/offers/new",
        data={**fields, "material_file": (io.BytesIO(just_under_limit), "valid.pdf")},
        content_type="multipart/form-data",
    )
    assert accepted.status_code == 302
    assert len(list(tmp_path.iterdir())) == 1

    exact_limit = b"%PDF-" + b"x" * (5 * 1024 * 1024 - 5)
    rejected = client.post(
        "/offers/new",
        data={**fields, "material_file": (io.BytesIO(exact_limit), "notes.pdf")},
        content_type="multipart/form-data",
    )
    assert rejected.status_code == 302
    assert len(list(tmp_path.iterdir())) == 1


def test_material_and_recording_visibility_are_authorized(client, tmp_path):
    teacher = _create_user("Visibility Teacher", "visibility-teacher@example.com")
    student = _create_user("Visibility Student", "visibility-student@example.com")
    stranger = _create_user("Visibility Stranger", "visibility-stranger@example.com")
    offer, _ = _create_offer(teacher, title="Visibility Test")
    offer.approval_status = "pending"
    offer.material_file = "existing.pdf"
    session = Session(
        offer_id=offer.id,
        start_time=datetime.now() - timedelta(hours=2),
        end_time=datetime.now() - timedelta(hours=1),
        recording_url="https://example.com/recording",
        recording_approval_status="approved",
    )
    db.session.add(session)
    db.session.commit()
    tmp_path.joinpath("existing.pdf").write_bytes(b"%PDF-1.7")
    client.application.config["MATERIAL_UPLOAD_FOLDER"] = str(tmp_path)

    _login(client, stranger.email)
    assert client.get(f"/offers/{offer.id}/material").status_code == 404
    assert client.get(f"/sessions/{session.id}/recording/view").status_code == 403

    offer.approval_status = "approved"
    db.session.commit()
    db.session.add(Enrollment(session_id=session.id, student_id=stranger.id, status="confirmed"))
    db.session.commit()
    material_response = client.get(f"/offers/{offer.id}/material")
    assert material_response.status_code == 200
    assert material_response.mimetype == "application/pdf"
    assert material_response.headers["Content-Disposition"].startswith("inline;")
    recording_response = client.get(f"/sessions/{session.id}/recording/view")
    assert recording_response.status_code == 302
    assert recording_response.headers["Location"] == session.recording_url


def test_dashboard_requires_login(client):
    response = client.get("/dashboard")

    assert response.status_code == 302


def test_explore_requires_login_and_preserves_destination(client):
    response = client.get("/explore")
    assert response.status_code == 302
    assert "/login?next=%2Fexplore" in response.headers["Location"]

    _create_user("Explore Student", "explore@example.com")
    db.session.commit()
    response = client.post(
        "/login?next=%2Fexplore",
        data={"email": "explore@example.com", "password": "TestPassword123"},
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/explore")


def test_temporary_password_forces_change_and_blocks_platform_pages(client):
    user = User(name="Temporary User", email="temporary@example.com")
    user.set_password("Temporary123")
    db.session.add(user)
    db.session.commit()

    response = client.post("/login", data={
        "email": "temporary@example.com",
        "password": "Temporary123",
    })
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/change-password")
    assert client.get("/dashboard").headers["Location"].endswith("/change-password")
    assert client.get("/explore").headers["Location"].endswith("/change-password")
    assert client.get("/profile").headers["Location"].endswith("/change-password")
    assert client.get("/sessions/history").headers["Location"].endswith("/change-password")


def test_password_change_validates_confirmation_and_length(client):
    user = User(name="Temporary User", email="temporary@example.com")
    user.set_password("Temporary123")
    db.session.add(user)
    db.session.commit()
    _login(client, user.email)

    mismatch = client.post("/change-password", data={
        "password": "NewPassword123",
        "password_confirmation": "Different123",
    }, follow_redirects=True)
    assert b"must match" in mismatch.data
    assert user.must_change_password is True

    too_short = client.post("/change-password", data={
        "password": "short",
        "password_confirmation": "short",
    }, follow_redirects=True)
    assert b"between 8 and 128" in too_short.data
    assert user.must_change_password is True


def test_successful_password_change_invalidates_old_password_and_preserves_admin(client):
    admin = User(name="Temporary Admin", email="temporary-admin@example.com", is_admin=True)
    admin.set_password("Temporary123")
    db.session.add(admin)
    db.session.commit()
    _login(client, admin.email)

    response = client.post("/change-password", data={
        "password": "Permanent123",
        "password_confirmation": "Permanent123",
    })
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")
    assert admin.must_change_password is False
    assert admin.is_admin is True
    assert admin.check_password("Permanent123")
    assert not admin.check_password("Temporary123")
    client.get("/logout")
    old_password_login = client.post("/login", data={
        "email": "temporary-admin@example.com",
        "password": "Temporary123",
    })
    assert old_password_login.status_code == 302
    assert old_password_login.headers["Location"].endswith("/login")
    new_password_login = client.post("/login", data={
        "email": "temporary-admin@example.com",
        "password": "Permanent123",
    })
    assert new_password_login.status_code == 302
    assert new_password_login.headers["Location"].endswith("/dashboard")
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/explore").status_code == 200


def test_duplicate_enrollment_rejected(client):
    user = User(
        name="Student",
        email="student@example.com",
        must_change_password=False,
    )
    user.set_password("TestPassword123")

    teacher = User(
        name="Teacher",
        email="teacher@example.com",
        must_change_password=False,
    )
    teacher.set_password("TestPassword123")

    skill = Skill(
        name="Python",
        category="Technology"
    )

    db.session.add_all([user, teacher, skill])
    db.session.commit()

    offer = Offer(
        teacher_id=teacher.id,
        skill_id=skill.id,
        title="Learn Python",
        level="Beginner"
    )

    db.session.add(offer)
    db.session.commit()

    session = Session(
        offer_id=offer.id,
        start_time=datetime.now(),
        end_time=datetime.now() + timedelta(hours=1)
    )

    db.session.add(session)
    db.session.commit()

    enrollment1 = Enrollment(
        session_id=session.id,
        student_id=user.id
    )

    db.session.add(enrollment1)
    db.session.commit()

    enrollment2 = Enrollment(
        session_id=session.id,
        student_id=user.id
    )

    db.session.add(enrollment2)

    with pytest.raises(Exception):
        db.session.commit()

    db.session.rollback()


def _create_user(name, email):
    user = User(name=name, email=email, must_change_password=False)
    user.set_password("TestPassword123")
    db.session.add(user)
    db.session.flush()
    return user


def _create_offer(teacher, title="Test Offer"):
    skill = Skill(name=f"Skill {title}", category="Academic")
    db.session.add(skill)
    db.session.flush()
    offer = Offer(
        teacher_id=teacher.id,
        skill_id=skill.id,
        title=title,
        level="Beginner",
    )
    db.session.add(offer)
    db.session.commit()
    return offer, skill


def _login(client, email):
    user = User.query.filter_by(email=email).one()
    with client.session_transaction() as session:
        session.clear()
        session["_user_id"] = str(user.id)
        session["_fresh"] = True

    # The test fixture keeps an app context open across requests. Flask-Login
    # caches current_user on that context, so clear the cache when switching
    # users (or from anonymous to authenticated) between test requests.
    g.pop("_login_user", None)


def test_profile_edit_allows_empty_bio_and_preserves_assigned_details(client):
    student = _create_user("Assigned Student", "assigned-student@example.com")
    student.grade = "11th Grade"
    db.session.commit()
    _login(client, student.email)

    assert client.get("/dashboard").status_code == 200
    profile = client.get(f"/profile/{student.id}")
    assert profile.status_code == 200
    assert b"Assigned Student" in profile.data
    assert b"11th Grade" in profile.data

    edit_page = client.get("/profile/edit")
    assert edit_page.status_code == 200
    assert b'name="bio"' in edit_page.data
    assert b'name="name"' not in edit_page.data
    assert b'name="grade"' not in edit_page.data
    assert b'name="courses_completed"' not in edit_page.data

    empty_bio_response = client.post(
        "/profile/edit",
        data={
            "bio": "",
            "name": "Changed Name",
            "grade": "12th Grade",
            "courses_completed": "Changed courses",
        },
    )
    assert empty_bio_response.status_code == 302
    db.session.refresh(student)
    assert student.bio == ""
    assert student.name == "Assigned Student"
    assert student.grade == "11th Grade"

    bio_response = client.post("/profile/edit", data={"bio": "I enjoy robotics."})
    assert bio_response.status_code == 302
    db.session.refresh(student)
    assert student.bio == "I enjoy robotics."
    assert student.name == "Assigned Student"
    assert student.grade == "11th Grade"

    update_response = client.post("/profile/edit", data={"bio": "I enjoy robotics and art."})
    assert update_response.status_code == 302
    db.session.refresh(student)
    assert student.bio == "I enjoy robotics and art."
    assert student.name == "Assigned Student"
    assert student.grade == "11th Grade"


def test_student_without_profile_completion_can_schedule_and_rsvp(client):
    teacher = _create_user("Assigned Teacher", "assigned-teacher@example.com")
    teacher.grade = "10th Grade"
    student = _create_user("Learner", "learner@example.com")
    offer, _ = _create_offer(teacher, title="Profile Optional Session")
    offer.approval_status = "approved"
    db.session.commit()
    _login(client, teacher.email)

    schedule_page = client.get(f"/offers/{offer.id}/schedule")
    assert schedule_page.status_code == 200

    session_date = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    schedule_response = client.post(
        f"/offers/{offer.id}/schedule",
        data={
            "session_date": session_date,
            "start_time": "12:00",
            "end_time": "13:00",
        },
    )
    assert schedule_response.status_code == 302
    session = Session.query.filter_by(offer_id=offer.id).one()
    assert session.start_time.strftime("%Y-%m-%d %H:%M") == f"{session_date} 12:00"

    _login(client, student.email)
    rsvp_response = client.post(
        f"/sessions/{session.id}/rsvp",
        data={"consent": "on"},
        follow_redirects=True,
    )
    assert rsvp_response.status_code == 200
    enrollment = Enrollment.query.filter_by(
        session_id=session.id,
        student_id=student.id,
    ).first()
    assert enrollment is not None, rsvp_response.data.decode()
    assert enrollment.status == "confirmed"


def test_offer_owner_can_delete_offer_without_sessions(client):
    teacher = _create_user("Teacher", "teacher@example.com")
    offer, _ = _create_offer(teacher)
    offer_id = offer.id
    _login(client, teacher.email)

    response = client.post(f"/offers/{offer_id}/delete")

    assert response.status_code == 302
    assert db.session.get(Offer, offer_id) is None


def test_other_user_cannot_delete_offer(client):
    teacher = _create_user("Teacher", "teacher@example.com")
    other = _create_user("Other", "other@example.com")
    offer, _ = _create_offer(teacher)
    _login(client, other.email)

    response = client.post(f"/offers/{offer.id}/delete")

    assert response.status_code == 403
    assert db.session.get(Offer, offer.id) is not None


def test_owner_can_delete_offer_with_past_session_without_rsvps(client):
    teacher = _create_user("Teacher", "teacher@example.com")
    offer, _ = _create_offer(teacher)
    session = Session(
        offer_id=offer.id,
        start_time=datetime.now() - timedelta(days=2),
        end_time=datetime.now() - timedelta(days=2) + timedelta(hours=1),
    )
    db.session.add(session)
    db.session.commit()
    _login(client, teacher.email)

    response = client.post(f"/offers/{offer.id}/delete")

    assert response.status_code == 302
    assert db.session.get(Offer, offer.id) is None
    assert db.session.get(Session, session.id) is None


def test_owner_cannot_delete_offer_when_upcoming_session_has_rsvps(client):
    teacher = _create_user("Teacher", "teacher-rsvp-delete@example.com")
    student = _create_user("Student", "student-rsvp-delete@example.com")
    offer, _ = _create_offer(teacher)
    session = Session(offer_id=offer.id, start_time=datetime.now() + timedelta(days=1), end_time=datetime.now() + timedelta(days=1, hours=1))
    db.session.add(session)
    db.session.flush()
    enrollment = Enrollment(session_id=session.id, student_id=student.id, status="confirmed")
    db.session.add(enrollment)
    db.session.commit()
    _login(client, teacher.email)

    response = client.post(f"/offers/{offer.id}/delete")

    assert response.status_code == 302
    assert db.session.get(Offer, offer.id) is not None
    assert db.session.get(Session, session.id) is not None


def test_admin_can_delete_any_offer_even_with_upcoming_rsvps(client):
    teacher = _create_user("Teacher", "teacher-admin-delete@example.com")
    student = _create_user("Student", "student-admin-delete@example.com")
    admin = _create_user("Admin", "admin-delete@example.com")
    admin.is_admin = True
    offer, _ = _create_offer(teacher)
    session = Session(offer_id=offer.id, start_time=datetime.now() + timedelta(days=1), end_time=datetime.now() + timedelta(days=1, hours=1))
    db.session.add(session)
    db.session.flush()
    db.session.add(Enrollment(session_id=session.id, student_id=student.id, status="confirmed"))
    db.session.commit()
    offer_id, session_id = offer.id, session.id
    _login(client, admin.email)

    response = client.post(f"/offers/{offer_id}/delete")

    assert response.status_code == 302
    assert db.session.get(Offer, offer_id) is None
    assert db.session.get(Session, session_id) is None


def test_deleting_offer_removes_lessons_comments_but_not_teacher(client):
    teacher = _create_user("Teacher", "teacher@example.com")
    offer, _ = _create_offer(teacher)
    lesson = Lesson(
        offer_id=offer.id,
        title="Part One",
        video_url="https://example.com/video",
    )
    comment = Comment(
        offer_id=offer.id,
        user_id=teacher.id,
        content="Useful note",
    )
    db.session.add_all([lesson, comment])
    db.session.commit()
    lesson_id, comment_id, teacher_id = lesson.id, comment.id, teacher.id
    offer_id = offer.id
    _login(client, teacher.email)

    response = client.post(f"/offers/{offer_id}/delete")

    assert response.status_code == 302
    assert db.session.get(Offer, offer_id) is None
    assert db.session.get(Lesson, lesson_id) is None
    assert db.session.get(Comment, comment_id) is None
    assert db.session.get(User, teacher_id) is not None


def test_request_owner_can_delete_request_and_upvotes_but_not_skill(client):
    owner = _create_user("Owner", "owner@example.com")
    voter = _create_user("Voter", "voter@example.com")
    skill = Skill(name="Shared Skill", category="Academic")
    db.session.add(skill)
    db.session.flush()
    learning_request = Request(
        student_id=owner.id,
        skill_id=skill.id,
        description="Learn this",
    )
    db.session.add(learning_request)
    db.session.flush()
    upvote = RequestUpvote(request_id=learning_request.id, user_id=voter.id)
    db.session.add(upvote)
    db.session.commit()
    request_id, upvote_id, skill_id = learning_request.id, upvote.id, skill.id
    _login(client, owner.email)

    response = client.post(f"/requests/{request_id}/delete")

    assert response.status_code == 302
    assert db.session.get(Request, request_id) is None
    assert db.session.get(RequestUpvote, upvote_id) is None
    assert db.session.get(Skill, skill_id) is not None


def test_other_user_cannot_delete_request(client):
    owner = _create_user("Owner", "owner@example.com")
    other = _create_user("Other", "other@example.com")
    skill = Skill(name="Request Skill", category="Academic")
    db.session.add(skill)
    db.session.flush()
    request_record = Request(
        student_id=owner.id,
        skill_id=skill.id,
        description="Learn this",
    )
    db.session.add(request_record)
    db.session.commit()
    _login(client, other.email)

    response = client.post(f"/requests/{request_record.id}/delete")

    assert response.status_code == 403
    assert db.session.get(Request, request_record.id) is not None


def test_comment_author_can_delete_comment_only(client):
    author = _create_user("Author", "author@example.com")
    offer, _ = _create_offer(author)
    comment = Comment(offer_id=offer.id, user_id=author.id, content="Delete me")
    db.session.add(comment)
    db.session.commit()
    comment_id, offer_id, author_id = comment.id, offer.id, author.id
    _login(client, author.email)

    response = client.post(f"/comments/{comment_id}/delete")

    assert response.status_code == 302
    assert db.session.get(Comment, comment_id) is None
    assert db.session.get(Offer, offer_id) is not None
    assert db.session.get(User, author_id) is not None


def test_other_user_cannot_delete_comment(client):
    author = _create_user("Author", "author@example.com")
    other = _create_user("Other", "other@example.com")
    offer, _ = _create_offer(author)
    comment = Comment(offer_id=offer.id, user_id=author.id, content="Keep me")
    db.session.add(comment)
    db.session.commit()
    _login(client, other.email)

    response = client.post(f"/comments/{comment.id}/delete")

    assert response.status_code == 403
    assert db.session.get(Comment, comment.id) is not None


def test_offer_teacher_can_delete_lesson_only(client):
    teacher = _create_user("Teacher", "teacher@example.com")
    offer, _ = _create_offer(teacher)
    lesson = Lesson(
        offer_id=offer.id,
        title="Part One",
        video_url="https://example.com/video",
    )
    db.session.add(lesson)
    db.session.commit()
    lesson_id, offer_id = lesson.id, offer.id
    _login(client, teacher.email)

    response = client.post(f"/lessons/{lesson_id}/delete")

    assert response.status_code == 302
    assert db.session.get(Lesson, lesson_id) is None
    assert db.session.get(Offer, offer_id) is not None


def test_other_user_cannot_delete_lesson(client):
    teacher = _create_user("Teacher", "teacher@example.com")
    other = _create_user("Other", "other@example.com")
    offer, _ = _create_offer(teacher)
    lesson = Lesson(
        offer_id=offer.id,
        title="Part One",
        video_url="https://example.com/video",
    )
    db.session.add(lesson)
    db.session.commit()
    _login(client, other.email)

    response = client.post(f"/lessons/{lesson.id}/delete")

    assert response.status_code == 403
    assert db.session.get(Lesson, lesson.id) is not None


@pytest.mark.parametrize("path", [
    "/offers/1/delete",
    "/requests/1/delete",
    "/comments/1/delete",
    "/lessons/1/delete",
])
def test_get_delete_routes_do_not_delete(client, path):
    response = client.get(path)

    assert response.status_code == 405


@pytest.mark.parametrize("path", [
    "/offers/1/delete",
    "/requests/1/delete",
    "/comments/1/delete",
    "/lessons/1/delete",
])
def test_unauthenticated_delete_routes_require_login(client, path):
    response = client.post(path)

    assert response.status_code == 302


def test_delete_routes_require_csrf_when_enabled(client):
    teacher = _create_user("Teacher", "teacher@example.com")
    offer, _ = _create_offer(teacher)
    client.application.config["WTF_CSRF_ENABLED"] = True
    with client.session_transaction() as session:
        session["_user_id"] = str(teacher.id)
        session["_fresh"] = True

    response = client.post(f"/offers/{offer.id}/delete")

    assert response.status_code == 400
    assert db.session.get(Offer, offer.id) is not None

def test_duplicate_upvote_rejected(client):
    user = User(
        name="Student",
        email="student@example.com",
        must_change_password=False,
    )
    user.set_password("TestPassword123")

    skill = Skill(
        name="Python",
        category="Technology"
    )

    db.session.add_all([user, skill])
    db.session.commit()

    request = Request(
        student_id=user.id,
        skill_id=skill.id,
        description="I want to learn Python"
    )

    db.session.add(request)
    db.session.commit()

    upvote1 = RequestUpvote(
        request_id=request.id,
        user_id=user.id
    )

    db.session.add(upvote1)
    db.session.commit()

    upvote2 = RequestUpvote(
        request_id=request.id,
        user_id=user.id
    )

    db.session.add(upvote2)

    with pytest.raises(Exception):
        db.session.commit()

    db.session.rollback()


def test_new_offer_starts_pending_and_is_not_in_explore(client):
    teacher = _create_user("Teacher", "teacher2@example.com")
    teacher.grade = "10"
    teacher.courses_completed = "Math"
    db.session.commit()
    _login(client, teacher.email)
    response = client.post("/offers/new", data={
        "skill_name": "Python", "category": "Academic", "title": "Python Basics",
        "description": "I will teach Python basics", "level": "Beginner",
        "format": "live", "max_attendees": "10", "session_date": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"), "start_time": "12:00", "end_time": "13:00", "meeting_link": "https://meet.google.com/example"
    }, follow_redirects=False)
    assert response.status_code == 302
    offer = Offer.query.filter_by(title="Python Basics").one()
    assert offer.approval_status == "pending"
    first_session = Session.query.filter_by(offer_id=offer.id).one()
    assert first_session.meeting_link == "https://meet.google.com/example"
    assert first_session.start_time.strftime("%Y-%m-%d %H:%M") == f"{(datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')} 12:00"
    explore = client.get("/explore")
    assert b"Python Basics" not in explore.data


def test_new_offer_notifies_admin_for_review(client):
    teacher = _create_user("Teacher", "offer-notify-teacher@example.com")
    admin = _create_user("Admin", "offer-notify-admin@example.com")
    admin.is_admin = True
    teacher.grade = "10"
    teacher.courses_completed = "Math"
    db.session.commit()
    _login(client, teacher.email)

    response = client.post("/offers/new", data={
        "skill_name": "Algebra", "category": "Mathematics", "title": "Algebra Basics",
        "description": "I will teach algebra basics", "level": "Beginner",
        "format": "live", "max_attendees": "10", "session_date": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"), "start_time": "12:00", "end_time": "13:00", "meeting_link": "https://meet.google.com/example"
    })

    assert response.status_code == 302
    notification = Notification.query.filter_by(
        user_id=admin.id,
        category="moderation",
    ).one()
    assert "Algebra Basics" in notification.message
    assert notification.link == "/admin/dashboard?offers_page=1"


def test_login_email_is_case_insensitive(client):
    user = _create_user("Case User", "case-user@example.com")
    user.set_password("TestPassword123")
    db.session.commit()

    response = client.post("/login", data={
        "email": "CASE-USER@EXAMPLE.COM",
        "password": "TestPassword123",
    })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")


def test_logged_out_pages_do_not_offer_registration_or_explore(client):
    homepage = client.get("/")
    login = client.get("/login")
    assert b"Sign up" not in homepage.data
    assert b"Register" not in homepage.data
    assert b"Explore" not in homepage.data
    assert b"Sign up" not in login.data
    assert b"Register" not in login.data


def test_admin_can_approve_offer(client):
    teacher = _create_user("Teacher", "teacher3@example.com")
    admin = _create_user("Admin", "admin3@example.com")
    admin.is_admin = True
    skill = Skill(name="Chess", category="Non-academic")
    db.session.add(skill); db.session.commit()
    offer = Offer(teacher_id=teacher.id, skill_id=skill.id, title="Chess", description="Chess basics", level="Beginner", approval_status="pending")
    db.session.add(offer); db.session.commit()
    _login(client, admin.email)
    response = client.post(f"/admin/offers/{offer.id}/review", data={"action":"approve"})
    assert response.status_code == 302
    assert db.session.get(Offer, offer.id).approval_status == "approved"


def test_admin_review_page_does_not_remove_recording_from_queue(client):
    admin = _create_user("Admin", "recording-queue-admin@example.com")
    admin.is_admin = True
    teacher = _create_user("Recording Teacher", "recording-queue-teacher@example.com")
    offer, _ = _create_offer(teacher, "Queue Recording")
    session = Session(
        offer_id=offer.id,
        start_time=datetime.now() - timedelta(hours=2),
        end_time=datetime.now() - timedelta(hours=1),
        recording_url="https://example.com/recording",
        recording_approval_status="submitted",
    )
    db.session.add(session)
    db.session.commit()
    _login(client, admin.email)

    response = client.get(f"/admin/sessions/{session.id}/review")

    assert response.status_code == 200
    assert db.session.get(Session, session.id).recording_approval_status == "submitted"
    dashboard = client.get("/admin/dashboard")
    assert b"Queue Recording" in dashboard.data


def test_admin_can_reject_session_completion(client):
    admin = _create_user("Admin", "completion-admin@example.com")
    admin.is_admin = True
    teacher = _create_user("Completion Teacher", "completion-teacher@example.com")
    offer, _ = _create_offer(teacher, "Completion Review")
    session = Session(
        offer_id=offer.id,
        start_time=datetime.now() - timedelta(hours=2),
        end_time=datetime.now() - timedelta(hours=1),
        recording_url="https://example.com/recording",
        recording_approval_status="submitted",
    )
    db.session.add(session)
    db.session.commit()
    _login(client, admin.email)

    response = client.post(
        f"/admin/sessions/{session.id}/reject-completion",
        data={"review_note": "Please provide a clearer recording."},
    )

    assert response.status_code == 302
    saved = db.session.get(Session, session.id)
    assert saved.recording_approval_status == "rejected"
    assert saved.recording_review_note == "Please provide a clearer recording."


def test_recording_requires_admin_approval_for_completion(client):
    teacher = _create_user("Teacher", "teacher4@example.com")
    student = _create_user("Student", "student4@example.com")
    skill = Skill(name="Python", category="Academic")
    db.session.add(skill); db.session.commit()
    offer = Offer(teacher_id=teacher.id, skill_id=skill.id, title="Python", description="Learn Python", level="Beginner", approval_status="approved")
    db.session.add(offer); db.session.commit()
    session = Session(offer_id=offer.id, start_time=datetime.now()-timedelta(hours=2), end_time=datetime.now()-timedelta(hours=1), recording_url="https://example.com/recording", recording_approval_status="submitted")
    db.session.add(session); db.session.commit()
    enrollment = Enrollment(session_id=session.id, student_id=student.id, status="confirmed", attended=True)
    db.session.add(enrollment); db.session.commit()
    assert session.is_completed is False
    admin = _create_user("Admin", "admin4@example.com"); admin.is_admin = True; db.session.commit()
    _login(client, admin.email)
    response = client.post(f"/admin/sessions/{session.id}/recording-review", data={"action":"approve"})
    assert response.status_code == 302
    assert db.session.get(Session, session.id).recording_approval_status == "approved"
    assert db.session.get(Session, session.id).is_completed is True


def test_admin_soft_deletes_session(client):
    teacher = _create_user("Teacher", "teacher5@example.com")
    admin = _create_user("Admin", "admin5@example.com"); admin.is_admin = True
    skill = Skill(name="Chess", category="Non-academic")
    db.session.add(skill); db.session.commit()
    offer = Offer(teacher_id=teacher.id, skill_id=skill.id, title="Chess", description="Chess", level="Beginner", approval_status="approved")
    db.session.add(offer); db.session.commit()
    session = Session(offer_id=offer.id, start_time=datetime.now()+timedelta(hours=1), end_time=datetime.now()+timedelta(hours=2))
    db.session.add(session); db.session.commit()
    _login(client, admin.email)
    response = client.post(f"/admin/sessions/{session.id}/delete")
    assert response.status_code == 302
    saved = db.session.get(Session, session.id)
    assert saved is not None and saved.deleted_at is not None


def test_how_to_use_requires_login_and_renders_guide_sections(client, tmp_path):
    guide_path = tmp_path / "SkillSync Platform Guide.pdf"
    guide_path.write_bytes(b"%PDF-1.4 test")
    client.application.config["SKILLSYNC_GUIDE_PATH"] = str(guide_path)

    assert client.get("/how-to-use").status_code == 302
    assert client.get("/how-to-use/guide.pdf").status_code == 302

    student = _create_user("Guide Student", "guide-student@example.com")
    _login(client, student.email)
    page = client.get("/how-to-use")
    assert page.status_code == 200
    assert b"Offer a skill" in page.data
    assert b"Explore and RSVP" in page.data
    assert b"Recordings and certificates" in page.data
    pdf = client.get("/how-to-use/guide.pdf")
    assert pdf.status_code == 200
    assert pdf.mimetype == "application/pdf"


def test_recorded_offer_requires_first_lesson_and_saves_it(client):
    teacher = _create_user("Recorded Teacher", "recorded-teacher@example.com")
    _login(client, teacher.email)
    response = client.post("/offers/new", data={
        "skill_name": "Photography", "category": "Art & Design",
        "title": "Photography Basics", "description": "Learn photography.",
        "level": "Beginner", "format": "recorded", "max_attendees": "10",
        "first_lesson_title": "Camera basics",
        "first_lesson_url": "https://example.com/lesson-one",
    })
    assert response.status_code == 302
    offer = Offer.query.filter_by(title="Photography Basics").one()
    lesson = Lesson.query.filter_by(offer_id=offer.id).one()
    assert lesson.title == "Camera basics"
    assert lesson.video_url == "https://example.com/lesson-one"
    assert offer.approval_status == "pending"


def test_deleting_offer_cleans_reports_certificates_feedback_and_rsvps(client):
    teacher = _create_user("Cascade Teacher", "cascade-teacher@example.com")
    student = _create_user("Cascade Student", "cascade-student@example.com")
    admin = _create_user("Cascade Admin", "cascade-admin@example.com")
    admin.is_admin = True
    offer, _ = _create_offer(teacher)
    session = Session(
        offer_id=offer.id,
        start_time=datetime.now() - timedelta(days=2),
        end_time=datetime.now() - timedelta(days=2) + timedelta(hours=1),
        recording_url="https://example.com/recording",
        recording_approval_status="approved",
    )
    db.session.add(session)
    db.session.flush()
    enrollment = Enrollment(session_id=session.id, student_id=student.id, status="confirmed", attended=True)
    feedback = Feedback(session_id=session.id, student_id=student.id, rating=5)
    certificate = Certificate(
        certificate_code="TEST-CERT-DELETE",
        session_id=session.id,
        recipient_id=teacher.id,
        issued_by_id=admin.id,
    )
    report = Report(
        reporter_id=student.id, offer_id=offer.id, target_key=f"offer:{offer.id}",
        reason="Test report",
    )
    db.session.add_all([enrollment, feedback, certificate, report])
    db.session.commit()
    ids = (offer.id, session.id, enrollment.id, feedback.id, certificate.id, report.id)
    _login(client, teacher.email)

    response = client.post(f"/offers/{ids[0]}/delete")
    assert response.status_code == 302
    for model, record_id in (
        (Offer, ids[0]), (Session, ids[1]), (Enrollment, ids[2]),
        (Feedback, ids[3]), (Certificate, ids[4]), (Report, ids[5]),
    ):
        assert db.session.get(model, record_id) is None


def test_rejected_offer_keeps_first_session_values_for_resubmission(client):
    teacher = _create_user("Resubmit Teacher", "resubmit-teacher@example.com")
    admin = _create_user("Resubmit Admin", "resubmit-admin@example.com")
    admin.is_admin = True
    _login(client, teacher.email)
    session_date = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    client.post("/offers/new", data={
        "skill_name": "Public Speaking", "category": "Communication & Public Speaking",
        "title": "Speaking Basics", "description": "Practice clear speaking.",
        "level": "Beginner", "format": "live", "max_attendees": "10",
        "session_date": session_date, "start_time": "14:00", "end_time": "15:00",
        "meeting_link": "https://meet.google.com/first-session",
    })
    offer = Offer.query.filter_by(title="Speaking Basics").one()
    first_session = Session.query.filter_by(offer_id=offer.id).one()
    session_id = first_session.id

    _login(client, admin.email)
    client.post(f"/admin/offers/{offer.id}/review", data={
        "action": "reject", "review_note": "Please clarify the outline."
    })
    _login(client, teacher.email)
    edit_page = client.get(f"/offers/{offer.id}/edit")
    assert edit_page.status_code == 200
    assert session_date.encode() in edit_page.data
    assert b"14:00" in edit_page.data
    assert b"15:00" in edit_page.data
    assert b"https://meet.google.com/first-session" in edit_page.data

    client.post(f"/offers/{offer.id}/edit", data={
        "skill_name": "Public Speaking", "category": "Communication & Public Speaking",
        "title": "Speaking Basics Updated", "description": "Practice clear speaking.",
        "level": "Beginner", "format": "live", "max_attendees": "10",
        "session_date": session_date, "start_time": "15:00", "end_time": "16:00",
        "meeting_link": "https://meet.google.com/updated-session",
    })
    db.session.refresh(offer)
    db.session.refresh(first_session)
    assert offer.approval_status == "pending"
    assert offer.title == "Speaking Basics Updated"
    assert first_session.id == session_id
    assert first_session.start_time.strftime("%H:%M") == "15:00"
    assert first_session.meeting_link == "https://meet.google.com/updated-session"


def test_dashboard_reminds_owner_to_schedule_first_session(client):
    teacher = _create_user("Teacher", "first-session-teacher@example.com")
    offer, _ = _create_offer(teacher, "Algebra Help")
    offer.approval_status = "approved"
    offer.format = "live"
    db.session.commit()
    _login(client, teacher.email)

    response = client.get("/dashboard")

    assert response.status_code == 200
    assert b"waiting for its first session" in response.data
    assert b"/offers/" + str(offer.id).encode() + b"/schedule" in response.data


def test_dashboard_stops_reminding_after_upcoming_session_is_scheduled(client):
    teacher = _create_user("Teacher", "scheduled-teacher@example.com")
    offer, _ = _create_offer(teacher, "Chemistry Help")
    offer.approval_status = "approved"
    offer.format = "live"
    db.session.add(Session(
        offer_id=offer.id,
        start_time=datetime.now() + timedelta(days=2),
        end_time=datetime.now() + timedelta(days=2, hours=1),
    ))
    db.session.commit()
    _login(client, teacher.email)

    response = client.get("/dashboard")

    assert response.status_code == 200
    assert b"waiting for its first session" not in response.data


def test_admin_can_send_announcement_to_all_students(client):
    admin = _create_user("Admin", "announcement-admin@example.com")
    admin.is_admin = True
    first = _create_user("First Student", "announcement-first@example.com")
    second = _create_user("Second Student", "announcement-second@example.com")
    db.session.commit()
    _login(client, admin.email)

    response = client.post("/admin/announcements/send", data={
        "title": "Welcome",
        "message": "Please explore the new sessions.",
    })

    assert response.status_code == 302
    notifications = Notification.query.filter_by(category="announcement").all()
    assert {item.user_id for item in notifications} == {first.id, second.id}
    assert all("Welcome" in item.message for item in notifications)


def test_admin_can_send_manual_message_to_selected_students(client):
    admin = _create_user("Admin", "message-admin@example.com")
    admin.is_admin = True
    selected = _create_user("Selected Student", "message-selected@example.com")
    other = _create_user("Other Student", "message-other@example.com")
    db.session.commit()
    _login(client, admin.email)

    response = client.post("/admin/messages/send", data={
        "recipient_ids": [str(selected.id)],
        "message": "Please schedule your first session.",
    })

    assert response.status_code == 302
    sent = Notification.query.filter_by(category="admin_message").all()
    assert len(sent) == 1
    assert sent[0].user_id == selected.id
    assert "schedule your first session" in sent[0].message
    assert Notification.query.filter_by(
        user_id=other.id, category="admin_message"
    ).count() == 0


def test_non_admin_cannot_send_announcement(client):
    student = _create_user("Student", "not-admin-announcement@example.com")
    db.session.commit()
    _login(client, student.email)

    response = client.post("/admin/announcements/send", data={
        "title": "Not allowed",
        "message": "This should not be sent.",
    })

    assert response.status_code == 403
    assert Notification.query.filter_by(category="announcement").count() == 0
