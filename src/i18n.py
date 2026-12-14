"""Bilingual (Greek / English) localization and persistent language preference."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

LangType = Literal["el", "en"]


def _settings_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "spysearch" / "settings.json"


def load_language() -> LangType:
    """Load persisted UI language ('el' or 'en'), honoring SPYSEARCH_INIT_LANG if set."""
    env_lang = os.environ.get("SPYSEARCH_INIT_LANG", "").strip().lower()
    if env_lang in ("el", "en"):
        return env_lang  # type: ignore[return-value]
    try:
        sp = _settings_path()
        if sp.exists():
            data = json.loads(sp.read_text(encoding="utf-8"))
            lang = str(data.get("lang", "el")).strip().lower()
            if lang in ("el", "en"):
                return lang  # type: ignore[return-value]
    except Exception:
        pass
    return "el"


def save_language(lang: LangType) -> None:
    """Persist selected UI language to XDG config."""
    try:
        sp = _settings_path()
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps({"lang": lang}, indent=2), encoding="utf-8")
    except Exception:
        pass


TRANSLATIONS: dict[str, dict[str, str]] = {
    "el": {
        "status_ready": "Έτοιμο • Βάση plocate",
        "status_searching": "Αναζήτηση στη βάση plocate...",
        "status_mode_photos": "Flat Φωτογραφίες",
        "status_mode_all": "Αποτελέσματα",
        "status_query_part": " για «{q}»",
        "status_counts": "{mode}{q_part}: {shown}/{total} αρχεία",
        "search_hint": "Αναζήτηση αρχείων ή φωτογραφιών (plocate)...",
        "search_clear_tooltip": "Καθαρισμός αναζήτησης",
        "search_btn": "Αναζήτηση",
        "camera_hint": "Φίλτρο κάμερας (π.χ. Sony, iPhone)...",
        "home_only": "Μόνο Home (~)",
        "basename_only": "Μόνο όνομα",
        "include_hidden": "Κρυφά (.*)",
        "cat_all": "Όλα",
        "cat_image": "Φωτογραφίες (Flat)",
        "cat_video": "Βίντεο",
        "cat_document": "Έγγραφα",
        "cat_audio": "Ήχος",
        "cat_archive": "Αρχεία",
        "cat_folder": "Φάκελοι",
        "sort_label": "Ταξινόμηση",
        "sort_dir_tooltip": "Φθίνουσα / Αύξουσα σειρά",
        "sort_mtime": "Τροποποίηση",
        "sort_date_taken": "Λήψη (EXIF)",
        "sort_ctime": "Δημιουργία",
        "sort_size": "Μέγεθος",
        "sort_name": "Όνομα",
        "sort_path": "Διαδρομή",
        "gps_filter_label": "Φίλτρο GPS",
        "gps_all": "GPS: Όλα",
        "gps_with": "Μόνο με GPS",
        "gps_without": "Χωρίς GPS",
        "limit_label": "Όριο",
        "zoom_tooltip": "Μέγεθος μικρογραφιών (ή Alt + Ρόδα Ποντικιού)",
        "view_toggle_tooltip": "Εναλλαγή Πλέγματος / Λίστας",
        "multi_select_tooltip": "Επιλογή πολλών αρχείων (Batch EXIF/GPS)",
        "help_tooltip": "Βοήθεια & Συντομεύσεις",
        "tray_tooltip": "Ελαχιστοποίηση στο System Tray",
        "exit_tooltip": "Πλήρης Έξοδος",
        "switch_lang_label": "EN",
        "switch_lang_tooltip": "Switch language to English",
        "batch_selected": "Επιλεγμένα: {cnt}",
        "batch_strip_gps": "Αφαίρεση GPS",
        "batch_strip_exif": "Καθαρισμός EXIF",
        "batch_select_all": "Επιλογή όλων",
        "batch_clear": "Αποεπιλογή",
        "batch_select_first": "Επίλεξε πρώτα φωτογραφίες.",
        "empty_state": "Δεν βρέθηκαν αρχεία για αυτή την αναζήτηση.",
        "load_more": "Φόρτωση +{step} ({shown}/{total})",
        "tip_zoom": "Tip: Alt + Ρόδα Ποντικιού για μεγέθυνση μικρογραφιών",
        "inspector_title": "Επιθεώρηση Αρχείου",
        "close_btn": "Κλείσιμο",
        "open_btn": "Άνοιγμα",
        "folder_btn": "Φάκελος",
        "copy_path_tooltip": "Αντιγραφή διαδρομής",
        "path_copied": "Η διαδρομή αντιγράφηκε.",
        "size_label": "Μέγεθος",
        "modified_label": "Τροποποίηση",
        "created_label": "Δημιουργία",
        "resolution_label": "Ανάλυση",
        "date_taken_label": "Ημ/νία Λήψης",
        "camera_label": "Κάμερα",
        "lens_label": "Φακός",
        "exposure_label": "Έκθεση",
        "gps_data_title": "Δεδομένα GPS",
        "gps_altitude": "Υψόμετρο: {alt} m",
        "gps_copy_tooltip": "Αντιγραφή συντεταγμένων",
        "gps_copied": "Οι συντεταγμένες GPS αντιγράφηκαν.",
        "gps_none": "Δεν υπάρχουν συντεταγμένες GPS.",
        "exif_edit_btn": "Επεξεργασία EXIF",
        "exif_strip_gps_btn": "Αφαίρεση GPS",
        "exif_strip_all_btn": "Καθαρισμός EXIF",
        "exif_all_tags": "Πλήρεις Ετικέτες EXIF ({cnt})",
        "has_gps_tooltip": "Διαθέτει GPS",
        "open_folder_tooltip": "Άνοιγμα φακέλου",
        "exif_edit_title": "Επεξεργασία EXIF • {name}",
        "exif_date_label": "Ημ/νία Λήψης (YYYY-MM-DD HH:MM:SS)",
        "exif_artist_label": "Δημιουργός / Artist",
        "exif_copyright_label": "Πνευματικά Δικαιώματα / Copyright",
        "exif_desc_label": "Περιγραφή / ImageDescription",
        "cancel_btn": "Ακύρωση",
        "save_btn": "Αποθήκευση",
        "help_title": "{app} v{ver} • Οδηγός & Πληροφορίες",
        "help_desc": "Γρήγορη αναζήτηση αρχείων Linux (plocate) με μεγενθυνόμενες μικρογραφίες, flat προβολή φωτογραφιών και διαχείριση EXIF/GPS.",
        "help_shortcuts_title": "Συντομεύσεις & Χρήση:",
        "help_s1": "• Alt + Ρόδα Ποντικιού (ή Ctrl + Ρόδα): Ζουμ μικρογραφιών",
        "help_s2": "• Enter στο πεδίο αναζήτησης: Άμεση αναζήτηση",
        "help_s3": "• Κλικ σε αρχείο: Προβολή & διαχείριση EXIF / GPS στο πλαϊνό panel",
        "help_s4": "• Διπλό κλικ: Άνοιγμα αρχείου με την προεπιλεγμένη εφαρμογή",
        "help_s5": "• Κουμπί — : Ελαχιστοποίηση στο System Tray  |  Κουμπί × : Έξοδος",
        "help_exiftool": "Εργαλείο exiftool διαθέσιμο: {status}",
        "yes": "Ναι",
        "no_exiftool": "Όχι (εγκαταστήστε libimage-exiftool-perl)",
        "clear_cache_btn": "Εκκαθάριση Cache Μικρογραφιών",
        "cache_cleared": "Διαγράφηκαν {cnt} προσωρινές μικρογραφίες.",
        "creator_btn": "Δημιουργός: Spyalekos",
        "folder_label": "Φάκελος",
        "plocate_missing": "Το 'plocate' δεν είναι εγκατεστημένο στο σύστημα.",
        "search_timeout": "Η αναζήτηση έληξε λόγω χρονικού ορίου.",
        "plocate_error": "Σφάλμα plocate: {err}",
        "exec_plocate_error": "Σφάλμα εκτέλεσης plocate: {exc}",
        "no_files_selected": "Δεν επιλέχθηκαν αρχεία.",
        "exiftool_missing": "Το εργαλείο 'exiftool' δεν βρέθηκε στο σύστημα.",
        "partial_error": "Ολοκληρώθηκαν {ok}/{total}. Σφάλμα: {err}",
        "gps_stripped_ok": "Αφαιρέθηκαν επιτυχώς τα δεδομένα GPS από {ok} αρχείο(α).",
        "exif_stripped_ok": "Καθαρίστηκαν τα μεταδεδομένα EXIF από {ok} αρχείο(α).",
        "exif_updated_ok": "Τα μεταδεδομένα EXIF ενημερώθηκαν.",
        "exif_update_fail": "Αποτυχία ενημέρωσης EXIF.",
        "tray_toggle": "Εμφάνιση / Απόκρυψη SpySearch",
        "tray_exit": "Έξοδος",
    },
    "en": {
        "status_ready": "Ready • plocate database",
        "status_searching": "Searching plocate database...",
        "status_mode_photos": "Flat Photos",
        "status_mode_all": "Results",
        "status_query_part": " for «{q}»",
        "status_counts": "{mode}{q_part}: {shown}/{total} files",
        "search_hint": "Search files or photos (plocate)...",
        "search_clear_tooltip": "Clear search",
        "search_btn": "Search",
        "camera_hint": "Camera filter (e.g. Sony, iPhone)...",
        "home_only": "Home only (~)",
        "basename_only": "Name only",
        "include_hidden": "Hidden (.*)",
        "cat_all": "All",
        "cat_image": "Photos (Flat)",
        "cat_video": "Videos",
        "cat_document": "Documents",
        "cat_audio": "Audio",
        "cat_archive": "Archives",
        "cat_folder": "Folders",
        "sort_label": "Sort by",
        "sort_dir_tooltip": "Descending / Ascending order",
        "sort_mtime": "Modified",
        "sort_date_taken": "Date Taken (EXIF)",
        "sort_ctime": "Created",
        "sort_size": "Size",
        "sort_name": "Name",
        "sort_path": "Path",
        "gps_filter_label": "GPS Filter",
        "gps_all": "GPS: All",
        "gps_with": "With GPS only",
        "gps_without": "Without GPS",
        "limit_label": "Limit",
        "zoom_tooltip": "Thumbnail size (or Alt + Mouse Wheel)",
        "view_toggle_tooltip": "Toggle Grid / List view",
        "multi_select_tooltip": "Multi-select files (Batch EXIF/GPS)",
        "help_tooltip": "Help & Shortcuts",
        "tray_tooltip": "Minimize to System Tray",
        "exit_tooltip": "Quit Application",
        "switch_lang_label": "ΕΛ",
        "switch_lang_tooltip": "Αλλαγή γλώσσας σε Ελληνικά",
        "batch_selected": "Selected: {cnt}",
        "batch_strip_gps": "Strip GPS",
        "batch_strip_exif": "Clear EXIF",
        "batch_select_all": "Select All",
        "batch_clear": "Deselect",
        "batch_select_first": "Select photos first.",
        "empty_state": "No files found for this search.",
        "load_more": "Load +{step} ({shown}/{total})",
        "tip_zoom": "Tip: Alt + Mouse Wheel to resize thumbnails",
        "inspector_title": "File Inspector",
        "close_btn": "Close",
        "open_btn": "Open",
        "folder_btn": "Folder",
        "copy_path_tooltip": "Copy path",
        "path_copied": "Path copied to clipboard.",
        "size_label": "Size",
        "modified_label": "Modified",
        "created_label": "Created",
        "resolution_label": "Resolution",
        "date_taken_label": "Date Taken",
        "camera_label": "Camera",
        "lens_label": "Lens",
        "exposure_label": "Exposure",
        "gps_data_title": "GPS Data",
        "gps_altitude": "Altitude: {alt} m",
        "gps_copy_tooltip": "Copy coordinates",
        "gps_copied": "GPS coordinates copied.",
        "gps_none": "No GPS coordinates found.",
        "exif_edit_btn": "Edit EXIF",
        "exif_strip_gps_btn": "Strip GPS",
        "exif_strip_all_btn": "Clear EXIF",
        "exif_all_tags": "All EXIF Tags ({cnt})",
        "has_gps_tooltip": "Has GPS",
        "open_folder_tooltip": "Open containing folder",
        "exif_edit_title": "Edit EXIF • {name}",
        "exif_date_label": "Date Taken (YYYY-MM-DD HH:MM:SS)",
        "exif_artist_label": "Artist / Creator",
        "exif_copyright_label": "Copyright",
        "exif_desc_label": "Description / ImageDescription",
        "cancel_btn": "Cancel",
        "save_btn": "Save",
        "help_title": "{app} v{ver} • Guide & Info",
        "help_desc": "Fast Linux file search (plocate) with zoomable thumbnails, flat photo view, and EXIF/GPS management.",
        "help_shortcuts_title": "Shortcuts & Usage:",
        "help_s1": "• Alt + Mouse Wheel (or Ctrl + Wheel): Zoom thumbnails",
        "help_s2": "• Enter in search box: Immediate search",
        "help_s3": "• Click file: View & manage EXIF / GPS in side panel",
        "help_s4": "• Double-click: Open file with default application",
        "help_s5": "• — button: Minimize to System Tray  |  × button: Quit",
        "help_exiftool": "exiftool available: {status}",
        "yes": "Yes",
        "no_exiftool": "No (install libimage-exiftool-perl)",
        "clear_cache_btn": "Clear Thumbnail Cache",
        "cache_cleared": "Removed {cnt} cached thumbnails.",
        "creator_btn": "Creator: Spyalekos",
        "folder_label": "Folder",
        "plocate_missing": "'plocate' is not installed on this system.",
        "search_timeout": "Search timed out.",
        "plocate_error": "plocate error: {err}",
        "exec_plocate_error": "Failed to run plocate: {exc}",
        "no_files_selected": "No files selected.",
        "exiftool_missing": "'exiftool' was not found on this system.",
        "partial_error": "Completed {ok}/{total}. Error: {err}",
        "gps_stripped_ok": "Successfully stripped GPS data from {ok} file(s).",
        "exif_stripped_ok": "Successfully cleared EXIF metadata from {ok} file(s).",
        "exif_updated_ok": "EXIF metadata updated.",
        "exif_update_fail": "Failed to update EXIF metadata.",
        "tray_toggle": "Show / Hide SpySearch",
        "tray_exit": "Exit",
    },
}


def t(key: str, lang: str = "el", **kwargs) -> str:
    """Return localized string for key in the requested language."""
    table = TRANSLATIONS.get(lang, TRANSLATIONS["el"])
    msg = table.get(key) or TRANSLATIONS["el"].get(key) or key
    if kwargs:
        try:
            return msg.format(**kwargs)
        except Exception:
            return msg
    return msg
