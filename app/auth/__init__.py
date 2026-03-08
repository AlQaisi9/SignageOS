from flask import Blueprint

# Create the Blueprint object
auth_bp = Blueprint('auth', __name__)

# Import routes at the bottom to avoid circular import errors
from app.auth import routes