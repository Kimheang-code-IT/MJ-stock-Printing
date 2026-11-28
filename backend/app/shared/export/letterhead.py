"""Configured invoice identity for reports; never fetch remote URLs during export."""
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from app.modules.administration.service import AdministrationService
from app.modules.administration.settings_service import get_app_info
from app.shared.storage.local_driver import LocalStorageDriver


@dataclass(frozen=True)
class Letterhead:
    name: str
    address: str = ""
    phone: str = ""
    email: str = ""
    logo: str | None = None
    description: str = ""


async def report_letterhead(session) -> Letterhead:
    info = await get_app_info(AdministrationService(session))
    logo_url = str(info.get("branding", {}).get("mainLogoUrl") or "")
    path = unquote(urlsplit(logo_url).path)
    logo = None
    if path.startswith("/api/v1/images/"):
        candidate = LocalStorageDriver().resolved_path(path.removeprefix("/api/v1/images/"))
        if candidate.is_file():
            logo = str(candidate)
    elif not logo_url or path == "/logo.png":
        candidate = Path(__file__).resolve().parents[2] / "assets" / "logo.png"
        if candidate.is_file():
            logo = str(candidate)
    return Letterhead(
        name=info["businessName"], address=info.get("address", ""),
        phone=info.get("supportPhone", ""), email=info.get("supportEmail", ""), logo=logo,
        description=info.get("description", ""),
    )
