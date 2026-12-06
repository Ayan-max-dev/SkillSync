from datetime import datetime
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename
import os
import secrets
import zipfile

from models import Certificate, Comment, Enrollment, Feedback, Lesson, Notification, Offer, Report, Request, Session, Skill, User, db


offers_bp = Blueprint("offers", __name__)

ALLOWED_CATEGORIES = {
    "Technology & Computing",
    "Mathematics",
    "Science",
    "Languages",
    "Music",
    "Art & Design",
    "Communication & Public Speaking",
    "Writing & Literature",
    "Sports & Fitness",
    "Business & Entrepreneurship",
    "Academic Skills & Study Techniques",
    "Life Skills",
    "Other",
    "Academic",
    "Non-academic",
}
ALLOWED_FORMATS = {"live", "recorded"}
ALLOWED_LEVELS = {"Beginner", "Intermediate", "Advanced"}
MATERIAL_TYPES = {
    ".pdf": ("application/pdf", "PDF"),
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "PowerPoint",
    ),
}


def bounded_text(value, max_length):
    value = (value or "").strip()
    return value if len(value) <= max_length else None


def positive_int(value, minimum=1, maximum=50):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if minimum <= value <= maximum else None


def valid_url(value, max_length=300):
    from urllib.parse import urlparse

    if not value or len(value) > max_length:
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def save_material(uploaded_file):
    if not uploaded_file or not uploaded_file.filename:
        return None, None
    original = secure_filename(uploaded_file.filename)
    extension = os.path.splitext(original)[1].lower() if original else ""
    if extension not in MATERIAL_TYPES:
        return None, "Only PDF and PPTX files are allowed."

    max_size = current_app.config["MATERIAL_MAX_BYTES"]
    uploaded_file.stream.seek(0, os.SEEK_END)
    file_size = uploaded_file.stream.tell()
    uploaded_file.stream.seek(0)
    if file_size >= max_size:
        return None, "Each uploaded file must be smaller than 5 MB."

    uploaded_file.stream.seek(0)
    header = uploaded_file.stream.read(5)
    uploaded_file.stream.seek(0)
    if extension == ".pdf" and header != b"%PDF-":
        return None, "The uploaded file is not a valid PDF."
    if extension == ".pptx":
        try:
            with zipfile.ZipFile(uploaded_file.stream) as archive:
                names = set(archive.namelist())
                if "[Content_Types].xml" not in names or not any(
                    name.startswith("ppt/") for name in names
                ):
                    return None, "The uploaded file is not a valid PPTX."
        except (zipfile.BadZipFile, OSError):
            return None, "The uploaded file is not a valid PPTX."
        finally:
            uploaded_file.stream.seek(0)

    folder = current_app.config["MATERIAL_UPLOAD_FOLDER"]
    os.makedirs(folder, exist_ok=True)
    stored = f"{secrets.token_hex(16)}{extension}"
    uploaded_file.save(os.path.join(folder, stored))
    return (stored, original), None


def notify_admins_of_pending_offer(offer):
    message = f"Offer '{offer.title}' from {offer.teacher.name} is awaiting review."
    link = url_for("admin.dashboard", offers_page=1)
    for admin in User.query.filter_by(is_admin=True).all():
        existing = Notification.query.filter_by(
            user_id=admin.id,
            category="moderation",
            message=message,
            link=link,
        ).first()
        if not existing:
            db.session.add(Notification(
                user_id=admin.id,
                category="moderation",
                message=message,
                link=link,
            ))


@offers_bp.route("/offers/<int:offer_id>")
def offer_detail(offer_id):
    offer = Offer.query.get_or_404(offer_id)

    # Hidden offers are visible only to administrators after moderation.
    if offer.status == "hidden" and not (current_user.is_authenticated and current_user.is_admin):
        abort(404)
    if offer.approval_status != "approved" and not (
        current_user.is_authenticated and (current_user.is_admin or current_user.id == offer.teacher_id)
    ):
        abort(404)

    return render_template("offer_detail.html", offer=offer, delete_blocked=(
        current_user.is_authenticated and not current_user.is_admin
        and current_user.id == offer.teacher_id
        and any(s.deleted_at is None and not s.is_cancelled and s.start_time > datetime.now() and s.enrollments for s in offer.sessions)
    ))


@offers_bp.route("/offers/<int:offer_id>/delete", methods=["POST"])
@login_required
def delete_offer(offer_id):
    offer = Offer.query.get_or_404(offer_id)

    is_admin = current_user.is_admin
    if not is_admin and current_user.id != offer.teacher_id:
        abort(403)

    if not is_admin:
        upcoming_sessions = [
            session for session in offer.sessions
            if session.deleted_at is None and not session.is_cancelled
            and session.start_time > datetime.now()
        ]
        if any(session.enrollments for session in upcoming_sessions):
            flash("This offer can't be deleted because students have RSVP'd to an upcoming session. Contact an administrator if it needs to be removed.")
            return redirect(url_for("offers.offer_detail", offer_id=offer.id))

    try:
        comments = list(offer.comments)
        sessions = list(offer.sessions)
        session_ids = [session.id for session in sessions]
        comment_ids = [comment.id for comment in comments]
        reports = Report.query.filter(
            db.or_(
                Report.offer_id == offer.id,
                Report.comment_id.in_(comment_ids) if comment_ids else db.false(),
                Report.session_id.in_(session_ids) if session_ids else db.false(),
            )
        ).all()
        for report in reports:
            db.session.delete(report)
        related_session_links = [f"%/sessions/{session_id}%" for session_id in session_ids]
        notification_query = Notification.query.filter(
            db.or_(
                Notification.message == f"Offer '{offer.title}' from {offer.teacher.name} is awaiting review.",
                *[Notification.link.like(pattern) for pattern in related_session_links],
            )
        )
        for notification in notification_query.all():
            db.session.delete(notification)
        for session in sessions:
            if session.certificate:
                db.session.delete(session.certificate)
            for feedback in list(session.feedback):
                db.session.delete(feedback)
            for enrollment in list(session.enrollments):
                db.session.delete(enrollment)
            db.session.delete(session)
        for lesson in list(offer.lessons):
            db.session.delete(lesson)
        for comment in comments:
            db.session.delete(comment)
        db.session.delete(offer)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("This offer could not be deleted safely.")
        return redirect(url_for("offers.offer_detail", offer_id=offer.id))

    flash("Offer deleted.")
    return redirect(url_for("main.explore"))


@offers_bp.route("/offers/new", methods=["GET", "POST"])
@login_required
def new_offer():
    return _save_offer()


@offers_bp.route("/offers/<int:offer_id>/edit", methods=["GET", "POST"])
@login_required
def edit_offer(offer_id):
    offer = Offer.query.get_or_404(offer_id)
    if offer.teacher_id != current_user.id:
        abort(403)
    return _save_offer(offer)


def _save_offer(existing=None):
    request_id = request.values.get("request_id", type=int)
    fulfilling_request = Request.query.get(request_id) if request_id else None
    offer_format = request.values.get("format", existing.format if existing else "live")
    if offer_format not in ALLOWED_FORMATS:
        offer_format = "live"

    if request.method == "POST":
        skill_name = bounded_text(request.form.get("skill_name"), 100)
        category = request.form.get("category")
        title = bounded_text(request.form.get("title"), 150)
        description = bounded_text(request.form.get("description"), 2000)
        level = request.form.get("level")
        format_choice = request.form.get("format", "live")
        max_attendees = positive_int(request.form.get("max_attendees", 10))
        material_url = bounded_text(request.form.get("material_url"), 500)
        material_file = request.files.get("material_file")
        session_date = bounded_text(request.form.get("session_date"), 10)
        start_str = bounded_text(request.form.get("start_time"), 5)
        end_str = bounded_text(request.form.get("end_time"), 5)
        meeting_link = bounded_text(request.form.get("meeting_link"), 300)
        first_lesson_title = bounded_text(request.form.get("first_lesson_title"), 150)
        first_lesson_url = bounded_text(request.form.get("first_lesson_url"), 300)
        first_session_times = None
        if format_choice == "live":
            try:
                first_start = datetime.strptime(f"{session_date} {start_str}", "%Y-%m-%d %H:%M")
                first_end = datetime.strptime(f"{session_date} {end_str}", "%Y-%m-%d %H:%M")
                if first_end <= first_start or first_start <= datetime.now():
                    raise ValueError
                first_session_times = (first_start, first_end)
            except (TypeError, ValueError):
                first_session_times = None

        if (not skill_name or category not in ALLOWED_CATEGORIES or not title or
                not description or level not in ALLOWED_LEVELS or
                format_choice not in ALLOWED_FORMATS or max_attendees is None or
                (material_url and not valid_url(material_url, 500)) or
                (format_choice == "live" and (first_session_times is None or not meeting_link or not valid_url(meeting_link))) or
                (format_choice == "recorded" and (not first_lesson_title or not first_lesson_url or not valid_url(first_lesson_url)))):
            flash("Check the offer details and complete the first session date/time or first recorded lesson link. The session must be in the future and end after it starts.")
            target = existing.id if existing else None
            return redirect(url_for("offers.edit_offer", offer_id=target) if target else url_for("offers.new_offer"))

        saved_material = None
        if material_file and material_file.filename:
            saved_material, material_error = save_material(material_file)
            if material_error:
                flash(material_error)
                target = existing.id if existing else None
                return redirect(url_for("offers.edit_offer", offer_id=target) if target else url_for("offers.new_offer"))

        skill = Skill.query.filter(db.func.lower(Skill.name) == skill_name.lower()).first()
        if not skill:
            skill = Skill(name=skill_name, category=category)
            db.session.add(skill)
            db.session.flush()

        if existing:
            offer = existing
            offer.skill_id = skill.id
            offer.title = title
            offer.description = description
            offer.level = level
            offer.category = category
            offer.max_attendees = max_attendees if format_choice == "live" else 0
            offer.format = format_choice
            offer.material_url = material_url
            if saved_material:
                offer.material_file, offer.material_name = saved_material
            offer.approval_status = "pending"
            offer.approval_note = None
            if format_choice == "live":
                first_session = Session.query.filter_by(offer_id=offer.id).order_by(Session.start_time.asc()).first()
                if first_session:
                    first_session.start_time, first_session.end_time = first_session_times
                    first_session.meeting_link = meeting_link or None
                    first_session.status = "scheduled"
                    first_session.deleted_at = None
                else:
                    db.session.add(Session(offer_id=offer.id, start_time=first_session_times[0], end_time=first_session_times[1], meeting_link=meeting_link or None))
            else:
                first_lesson = Lesson.query.filter_by(offer_id=offer.id).order_by(Lesson.order.asc()).first()
                if first_lesson:
                    first_lesson.title = first_lesson_title
                    first_lesson.video_url = first_lesson_url
                else:
                    db.session.add(Lesson(offer_id=offer.id, title=first_lesson_title, video_url=first_lesson_url, order=0))
            notify_admins_of_pending_offer(offer)
            db.session.commit()
            flash("Your changes and first session details were submitted for admin review.")
            return redirect(url_for("offers.offer_detail", offer_id=offer.id))

        offer = Offer(
            teacher_id=current_user.id,
            skill_id=skill.id,
            title=title,
            description=description,
            level=level,
            category=category,
            max_attendees=max_attendees if format_choice == "live" else 0,
            format=format_choice,
            approval_status="pending",
            material_url=material_url,
        )
        if saved_material:
            offer.material_file, offer.material_name = saved_material
        db.session.add(offer)

        if fulfilling_request:
            fulfilling_request.status = "fulfilled"

        db.session.flush()
        if format_choice == "live":
            db.session.add(Session(offer_id=offer.id, start_time=first_session_times[0], end_time=first_session_times[1], meeting_link=meeting_link or None))
        else:
            db.session.add(Lesson(offer_id=offer.id, title=first_lesson_title, video_url=first_lesson_url, order=0))
        notify_admins_of_pending_offer(offer)
        db.session.commit()
        flash("Your offer and first session details were submitted for admin review.")
        return redirect(url_for("offers.offer_detail", offer_id=offer.id))

    first_session = (Session.query.filter_by(offer_id=existing.id).order_by(Session.start_time.asc()).first() if existing and offer_format == "live" else None)
    first_lesson = (Lesson.query.filter_by(offer_id=existing.id).order_by(Lesson.order.asc()).first() if existing and offer_format == "recorded" else None)
    return render_template("new_offer.html", fulfilling_request=fulfilling_request, offer_format=offer_format, offer=existing, editing=bool(existing), first_session=first_session, first_lesson=first_lesson, today=datetime.now().strftime("%Y-%m-%d"))


@offers_bp.route("/offers/<int:offer_id>/material")
@login_required
def offer_material(offer_id):
    offer = Offer.query.get_or_404(offer_id)
    if offer.approval_status != "approved" and not (current_user.is_admin or current_user.id == offer.teacher_id):
        abort(404)
    if not offer.material_file:
        abort(404)
    material_path = os.path.join(
        current_app.config["MATERIAL_UPLOAD_FOLDER"], offer.material_file
    )
    material_root = os.path.realpath(current_app.config["MATERIAL_UPLOAD_FOLDER"])
    if os.path.commonpath((material_root, os.path.realpath(material_path))) != material_root:
        abort(404)
    if not os.path.isfile(material_path):
        abort(404)
    extension = os.path.splitext(offer.material_file)[1].lower()
    mimetype, _ = MATERIAL_TYPES.get(extension, ("application/octet-stream", "Material"))
    return send_file(
        material_path,
        mimetype=mimetype,
        as_attachment=extension == ".pptx",
        download_name=offer.material_name or os.path.basename(material_path),
    )


@offers_bp.route("/offers/<int:offer_id>/lessons", methods=["GET", "POST"])
@login_required
def manage_lessons(offer_id):
    offer = Offer.query.get_or_404(offer_id)

    if offer.teacher_id != current_user.id:
        flash("Only the teacher who posted this offer can manage lessons.")
        return redirect(url_for("offers.offer_detail", offer_id=offer.id))

    if offer.format != "recorded":
        flash("This offer isn't a recorded course.")
        return redirect(url_for("offers.offer_detail", offer_id=offer.id))

    if request.method == "POST":
        lesson_title = bounded_text(request.form.get("lesson_title"), 150)
        video_url = bounded_text(request.form.get("video_url"), 300)

        if not lesson_title or not video_url or not valid_url(video_url):
            flash("Enter a lesson title and valid HTTP or HTTPS video link.")
            return redirect(url_for("offers.manage_lessons", offer_id=offer.id))

        next_order = len(offer.lessons)
        lesson = Lesson(offer_id=offer.id, title=lesson_title, video_url=video_url, order=next_order)
        db.session.add(lesson)
        # Any new recorded-course lesson must be reviewed again before the course is public.
        if offer.approval_status == "approved":
            offer.approval_status = "pending"
            offer.approval_note = None
            notify_admins_of_pending_offer(offer)
        db.session.commit()
        flash("Lesson added. The course has been sent for admin review again.")
        return redirect(url_for("offers.manage_lessons", offer_id=offer.id))

    sorted_lessons = sorted(offer.lessons, key=lambda l: l.order)
    return render_template("manage_lessons.html", offer=offer, lessons=sorted_lessons)


@offers_bp.route("/offers/<int:offer_id>/comments", methods=["POST"])
@login_required
def add_comment(offer_id):
    offer = Offer.query.get_or_404(offer_id)
    content = bounded_text(request.form.get("content"), 2000)

    if not content:
        flash("Comment can't be empty or longer than 2,000 characters.")
        return redirect(url_for("offers.offer_detail", offer_id=offer.id))

    comment = Comment(offer_id=offer.id, user_id=current_user.id, content=content)
    db.session.add(comment)
    db.session.commit()
    return redirect(url_for("offers.offer_detail", offer_id=offer.id))


@offers_bp.route("/comments/<int:comment_id>/delete", methods=["POST"])
@login_required
def delete_comment(comment_id):
    comment = Comment.query.get_or_404(comment_id)

    if current_user.id != comment.user_id:
        abort(403)

    offer_id = comment.offer_id
    try:
        db.session.delete(comment)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("This comment could not be deleted safely.")
        return redirect(url_for("offers.offer_detail", offer_id=offer_id))

    flash("Comment deleted.")
    return redirect(url_for("offers.offer_detail", offer_id=offer_id))


@offers_bp.route("/lessons/<int:lesson_id>/delete", methods=["POST"])
@login_required
def delete_lesson(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    offer = lesson.offer

    if current_user.id != offer.teacher_id:
        abort(403)

    try:
        db.session.delete(lesson)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("This lesson could not be deleted safely.")
        return redirect(url_for("offers.manage_lessons", offer_id=offer.id))

    flash("Lesson deleted.")
    return redirect(url_for("offers.manage_lessons", offer_id=offer.id))
