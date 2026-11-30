from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from models import Offer, User, db


profiles_bp = Blueprint("profiles", __name__)


def bounded_text(value, max_length):
    value = (value or "").strip()
    return value if len(value) <= max_length else None


@profiles_bp.route("/profile")
@login_required
def my_profile():
    return redirect(url_for("profiles.view_profile", user_id=current_user.id))


@profiles_bp.route("/profile/<int:user_id>")
@login_required
def view_profile(user_id):
    user = db.get_or_404(User, user_id)
    return render_template("profile.html", profile_user=user)


@profiles_bp.route("/profile/edit", methods=["GET", "POST"])
@login_required
def edit_profile():
    if request.method == "POST":
        bio = bounded_text(request.form.get("bio"), 2000)
        if bio is None:
            flash("Bio must be 2000 characters or fewer.", "warning")
            return redirect(url_for("profiles.edit_profile"))

        current_user.bio = bio
        db.session.commit()
        flash("Profile updated!")
        return redirect(url_for("main.dashboard"))
    return render_template("edit_profile.html")
