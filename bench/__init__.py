"""Banc d'essai reproductible de LLM locaux servis par llama-server."""
from pathlib import Path

__version__ = "0.1.0"
ROOT = Path(__file__).resolve().parent.parent


class Rejected(Exception):
    """Le run ne correspond pas au profil : rien ne doit être écrit."""
