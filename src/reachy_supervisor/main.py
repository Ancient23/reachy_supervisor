"""Reachy Supervisor: the Reachy Mini conversation app plus Claude Code monitoring.

This app does not copy the conversation app. It depends on it, selects our
profile and voice tools through the documented environment variables, and adds
the hook receiver to the same web server.
"""

from __future__ import annotations
import os
import logging
import threading
from pathlib import Path


_PACKAGE_DIR = Path(__file__).parent



def default_instance_dir() -> Path:
    """Return this app's own data folder, separate from the stock conversation app's."""
    from platformdirs import user_config_dir

    return Path(user_config_dir("reachy_mini")) / "supervisor_app"


def editable_profiles_dir() -> Path:
    """Return the profiles folder for the conversation app.

    The persona is copied to the data folder, so the dashboard can edit it
    without a change to the installed package. If that fails, the packaged
    persona is used and it cannot be edited.
    """
    from .config_store import sync_default_profile

    try:
        return sync_default_profile(Path(os.environ["REACHY_MINI_INSTANCE_PATH"]) / "profiles")
    except OSError:
        return _PACKAGE_DIR / "profiles"


# The conversation app reads these when it is imported, so set them first.
# Without the instance path, the app would share saved settings and memory with the stock conversation app.
os.environ.setdefault("REACHY_MINI_INSTANCE_PATH", str(default_instance_dir()))
os.environ.setdefault("REACHY_MINI_EXTERNAL_PROFILES_DIRECTORY", str(editable_profiles_dir()))
os.environ.setdefault("REACHY_MINI_EXTERNAL_TOOLS_DIRECTORY", str(_PACKAGE_DIR / "voice_tools"))
os.environ.setdefault("REACHY_MINI_CUSTOM_PROFILE", "supervisor")

from reachy_mini import ReachyMini  # noqa: E402
from reachy_mini_conversation_app.main import ReachyMiniConversationApp  # noqa: E402
from reachy_mini_conversation_app.config import resolve_instance_path  # noqa: E402

from .routes import mount_routes  # noqa: E402
from .runtime import Settings, Supervisor, set_supervisor  # noqa: E402


logger = logging.getLogger(__name__)


def load_instance_env(instance_dir: Path) -> None:
    """Load `.env` from the app's instance folder, if it exists."""
    env_path = instance_dir / ".env"
    if not env_path.is_file():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(dotenv_path=str(env_path), override=True)
    except Exception as exc:
        logger.warning("Could not load %s: %s", env_path, type(exc).__name__)


class ReachySupervisorApp(ReachyMiniConversationApp):  # type: ignore[misc]
    """Reachy Mini Apps entry point."""

    # Reachy Mini Control opens this page for the app. The conversation app's own page stays at "/".
    custom_app_url = "http://0.0.0.0:7860/supervisor/"

    def run(self, reachy_mini: ReachyMini, stop_event: threading.Event) -> None:
        """Start the supervisor, then run the conversation app."""
        instance_dir = resolve_instance_path(self._get_instance_path().parent)
        load_instance_env(instance_dir)
        supervisor = Supervisor(Settings.from_env(), state_path=instance_dir / "sessions.json")
        set_supervisor(supervisor)
        if self.settings_app is not None:
            mount_routes(self.settings_app, supervisor)
        supervisor.start(stop_event)
        super().run(reachy_mini, stop_event)


if __name__ == "__main__":
    app = ReachySupervisorApp()
    try:
        app.wrapped_run()
    except KeyboardInterrupt:
        app.stop()
