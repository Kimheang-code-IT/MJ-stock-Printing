"""Configured invoice identity for reports; never fetch remote URLs during export."""
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from app.modules.administration.service import AdministrationService
from app.modules.administration.settings_service import get_app_info
from app.shared.storage.local_driver import LocalStorageDriver


# Fixed print wording explicitly requested by the owner, overriding Settings.
LETTERHEAD_ADDRESS = 'អាសយដ្ឋាន៖ ផ្ទះលេខ ១៦៨ ផ្លូវ ១១ បុរីពិភពថ្មី ផ្លូវជាតិលេខ ០៣ គម្រោង ០១ រាជធានីភ្នំពេញ\nAddress: #168, Street 11, New World Borey, National Road No. 03, Project 01, Phnom Penh'
LETTERHEAD_PHONE = 'Telephone No.: +855 081 99 25 15 / 096 20 21 233 / 068 99 25 15 / 099 99 25 15'
DOCUMENT_NOTES = (
    'សម្រាប់អតិថិជន តាមបណ្តាលខេត្ត/ក្រុង សុំធ្វើទូទាត់ជាមុន ទើបធ្វើជូន។',
    'ការទូទាត់ត្រូវកំណត់ក្នុងរយៈពេល 10 ថ្ងៃបន្ទាប់ពីថ្ងៃចេញវិក្កយបត្រ។',
    'សូមពិនិត្យមើលអោយបានត្រឹមត្រូវ មុនធ្វើការកក់ប្រាក់ ឬទូទាត់។',
    'ទំនិញទិញរួច មិនអាចប្តូរប្រាក់វិញបានទេ។',
    'អតិថិជនបញ្ជាក់ (ខ្នាត ទំហំ ចំនួន) អោយបានត្រូវ។',
)


@dataclass(frozen=True)
class Letterhead:
    name: str
    address: str = LETTERHEAD_ADDRESS
    phone: str = LETTERHEAD_PHONE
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
        name=info["businessName"], address=LETTERHEAD_ADDRESS,
        phone=LETTERHEAD_PHONE, email=info.get("supportEmail", ""), logo=logo,
        description=info.get("description", ""),
    )
