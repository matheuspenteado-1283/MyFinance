from flask import Blueprint
bp = Blueprint('sid', __name__)
from . import chat, routes  # noqa
