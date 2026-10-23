"""
Сервис формирования официальных PDF-документов для миграционного процесса PORTUS:
1. Официальный трилингвальный бланк 48 стран Департамента миграции Литвы (MIGRIS).
2. Сводное миграционное досье кандидата (14 вопросов) с цифровой подписью.
"""

import os
import io
import base64
import json
import logging
from typing import Any, Union
from PIL import Image

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    Image as RLImage,
    KeepTogether,
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.pdfmetrics import registerFontFamily

from ..core.config import settings
from ..data.countries import OFFICIAL_COUNTRIES

logger = logging.getLogger("portus.pdf")

# ---------------------------------------------------------------------------
# Регистрация шрифтов с поддержкой кириллицы и литовских символов (ą, č, ę, ė, į, š, ų, ū, ž)
# ---------------------------------------------------------------------------
FONT_NAME = "Arial"
FONT_NAME_BOLD = "Arial-Bold"
FONT_NAME_ITALIC = "Arial-Italic"
FONT_NAME_BOLDITALIC = "Arial-BoldItalic"

SYSTEM_FONT_PATHS = {
    "normal": [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "bold": [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "italic": [
        "/System/Library/Fonts/Supplemental/Arial Italic.ttf",
        "/Library/Fonts/Arial Italic.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
    ],
    "boldItalic": [
        "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf",
        "/Library/Fonts/Arial Bold Italic.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
    ],
}

def setup_fonts():
    """Регистрирует шрифты TrueType для корректного отображения всех языков."""
    try:
        arial_path = "/System/Library/Fonts/Supplemental/Arial.ttf"
        arial_bold = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
        arial_ital = "/System/Library/Fonts/Supplemental/Arial Italic.ttf"
        arial_bi = "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf"

        # Linux fallback
        if not os.path.exists(arial_path):
            for dejavu in ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf"]:
                if os.path.exists(dejavu):
                    arial_path = dejavu
                    arial_bold = dejavu
                    arial_ital = dejavu
                    arial_bi = dejavu
                    break

        if os.path.exists(arial_path):
            pdfmetrics.registerFont(TTFont("Arial", arial_path))
            pdfmetrics.registerFont(TTFont("Arial-Bold", arial_bold if os.path.exists(arial_bold) else arial_path))
            pdfmetrics.registerFont(TTFont("Arial-Italic", arial_ital if os.path.exists(arial_ital) else arial_path))
            pdfmetrics.registerFont(TTFont("Arial-BoldItalic", arial_bi if os.path.exists(arial_bi) else arial_path))

            registerFontFamily(
                "Arial",
                normal="Arial",
                bold="Arial-Bold",
                italic="Arial-Italic",
                boldItalic="Arial-BoldItalic",
            )
            return "Arial"
    except Exception as e:
        logger.warning(f"Ошибка регистрации шрифта Arial: {e}")

    return "Helvetica"

ACTIVE_FONT = setup_fonts()

# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def get_field(data: Any, field_name: str, default: Any = "") -> Any:
    """Извлекает поле как из словаря, так и из модели SQLAlchemy/Pydantic."""
    if isinstance(data, dict):
        val = data.get(field_name, default)
    else:
        val = getattr(data, field_name, default)
    return default if val is None else val

def decode_base64_image(data_url: str) -> Union[io.BytesIO, None]:
    """Декодирует data:image/png;base64,... или загружает файл с диска в объект BytesIO для ReportLab."""
    if not data_url or not isinstance(data_url, str):
        return None
    try:
        data_clean = data_url.strip()
        img_bytes = None

        if data_clean.startswith("/uploads/"):
            disk_path = os.path.join(settings.BASE_DIR, "..", data_clean.lstrip("/"))
            if os.path.exists(disk_path):
                with open(disk_path, "rb") as f:
                    img_bytes = f.read()
        elif os.path.exists(data_clean):
            with open(data_clean, "rb") as f:
                img_bytes = f.read()
        elif "," in data_clean:
            b64_part = data_clean.split(",", 1)[1]
            img_bytes = base64.b64decode(b64_part)

        if not img_bytes:
            return None

        img = Image.open(io.BytesIO(img_bytes))

        # Если изображение с прозрачностью RGBA, накладываем на белый фон
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode != "RGBA":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[3])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        out_io = io.BytesIO()
        img.save(out_io, format="PNG")
        out_io.seek(0)
        return out_io
    except Exception as e:
        logger.error(f"Ошибка декодирования подписи: {e}")
        return None

# ---------------------------------------------------------------------------
# 1. Генерация официального бланка 48 стран (Департамент миграции Литвы)
# ---------------------------------------------------------------------------

def generate_lithuania_declaration_pdf(app_data: Any, output_path: str) -> str:
    """
    Генерирует официальный трилингвальный бланк Департамента миграции Литвы
    'SĄRAŠAS UŽSIENIO VALSTYBIŲ, KURIOSE / LIST OF FOREIGN COUNTRIES WHICH / СПИСОК ИНОСТРАННЫХ ГОСУДАРСТВ...'
    """
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=24,
        rightMargin=24,
        topMargin=20,
        bottomMargin=20,
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "DocTitle",
        fontName=ACTIVE_FONT,
        fontSize=10,
        leading=13,
        alignment=1,  # Center
        textColor=colors.black,
    )

    sub_title_style = ParagraphStyle(
        "DocSubTitle",
        fontName=ACTIVE_FONT,
        fontSize=8,
        leading=10.5,
        alignment=1,
        textColor=colors.HexColor("#333333"),
    )

    body_style = ParagraphStyle(
        "DocBody",
        fontName=ACTIVE_FONT,
        fontSize=7.5,
        leading=9.5,
        textColor=colors.black,
    )

    body_bold = ParagraphStyle(
        "DocBodyBold",
        fontName=ACTIVE_FONT,
        fontSize=7.5,
        leading=9.5,
        textColor=colors.black,
    )

    story = []

    # Заголовок документа
    story.append(Paragraph(
        "<b>SĄRAŠAS UŽSIENIO VALSTYBIŲ, KURIOSE / LIST OF FOREIGN COUNTRIES WHICH / СПИСОК ИНОСТРАННЫХ ГОСУДАРСТВ, КОТОРЫЕ</b>",
        title_style
    ))
    story.append(Spacer(1, 4))

    full_name = str(get_field(app_data, "full_name", "")).strip().upper()
    birth_date = str(get_field(app_data, "birth_date", "")).strip()

    candidate_header = f"<b>{full_name}</b>, {birth_date}" if birth_date else f"<b>{full_name}</b>"
    story.append(Paragraph(candidate_header, title_style))
    story.append(Paragraph(
        "(užsieniečio vardas (-ai), pavardė (-ės), gimimo data / name (s), family name (s), date of birth / имя, фамилия, дата рождения иностранца)",
        sub_title_style
    ))
    story.append(Spacer(1, 8))

    # Выбор цели подачи (первичная выдача vs замена/продление)
    is_first_time = get_field(app_data, "declaration_purpose", "first_time") == "first_time"
    check1 = "[ X ]" if is_first_time else "[   ]"
    check2 = "[ X ]" if not is_first_time else "[   ]"

    story.append(Paragraph(
        f"<b>{check1} LANKĖSI IR (AR) GYVENO IKI ATVYKIMO Į LIETUVOS RESPUBLIKĄ / VISITED (OR) STAYED BEFORE ARRIVAL TO THE REPUBLIC OF LITHUANIA / ПОСЕЩАЛ И (ИЛИ) В КОТОРЫХ ПРОЖИВАЛ ДО ПРИБЫТИЯ В ЛИТОВСКОЕ ГОСУДАРСТВО</b><br/><i>(pildoma prašant pirmą kartą išduoti leidimą laikinai gyventi)</i>",
        body_style
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        f"<b>{check2} LANKĖSI IR (AR) GYVENO TURIMO LEIDIMO LAIKINAI GYVENTI GALIOJIMO LAIKOTARPIU / VISITED (OR) STAYED DURING THE PERIOD OF VALIDITY OF THE TEMPORARY RESIDENCE PERMIT / ПОСЕЩАЛ И (ИЛИ) В КОТОРЫХ ПРОЖИВАЛ В ПЕРИОД ДЕЙСТВИЯ РАЗРЕШЕНИЯ НА ВРЕМЕННОЕ ПРОЖИВАНИЕ</b><br/><i>(pildoma prašant pakeisti leidimą laikinai gyventi)</i>",
        body_style
    ))
    story.append(Spacer(1, 6))

    # Парсинг отмеченных стран
    visited_map = {}
    visited_raw = get_field(app_data, "visited_countries", {})
    if isinstance(visited_raw, str):
        try:
            visited_map = json.loads(visited_raw)
        except Exception:
            visited_map = {}
    elif isinstance(visited_raw, dict):
        visited_map = visited_raw

    # Таблица 48 стран
    table_data = [
        [
            Paragraph("<b>Nr. / No. / №</b>", body_style),
            Paragraph("<b>Valstybės pavadinimas / Country / Государство</b>", body_style),
            Paragraph("<b>Ar lankėsi / Visited / Посещал (Laikotarpis / Period / Период)</b>", body_style),
        ]
    ]

    visited_row_indices = []

    for idx, item in enumerate(OFFICIAL_COUNTRIES, start=1):
        cid_str = str(item["id"])
        cid_int = item["id"]

        has_key = (cid_str in visited_map) or (cid_int in visited_map)
        c_info = visited_map.get(cid_str) if cid_str in visited_map else visited_map.get(cid_int)

        is_visited = False
        period_text = ""

        if has_key and c_info is not None:
            if isinstance(c_info, str):
                is_visited = True
                period_text = c_info.strip()
            elif isinstance(c_info, dict):
                is_visited = bool(c_info.get("visited", True))
                dates = c_info.get("dates") or c_info.get("period") or ""
                purpose = c_info.get("purpose") or ""
                parts = [p for p in (dates, purpose) if p]
                period_text = " • ".join(parts)
            elif isinstance(c_info, bool):
                is_visited = c_info
            elif isinstance(c_info, (int, float)):
                is_visited = True
                period_text = str(c_info)

        if is_visited:
            visited_row_indices.append(idx)
            check_symbol = "<font color='#15803d'><b>[ X ] TAIP / YES / ДА</b></font>"
            if period_text:
                period_label = f"<br/><font color='#1e3a8a'><b>(laikotarpis / period / период: {period_text})</b></font>"
            else:
                period_label = "<br/><font color='#1e3a8a'><i>(laikotarpis: указано заявителем)</i></font>"
        else:
            check_symbol = "<font color='#64748b'>[ X ] NE / NO / НЕТ</font>"
            period_label = ""

        country_title = f"<b>{item['lt']}</b> / {item['en']} / {item['ru']}"

        table_data.append([
            Paragraph(f"{item['id']}.", body_style),
            Paragraph(country_title, body_style),
            Paragraph(f"{check_symbol}{period_label}", body_style),
        ])

    table_styles = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2e8f0")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]

    # Подсветка строк с посещенными странами мягким приятным фоном
    for r_idx in visited_row_indices:
        table_styles.append(("BACKGROUND", (0, r_idx), (-1, r_idx), colors.HexColor("#eff6ff")))

    country_table = Table(table_data, colWidths=[30, 305, 210])
    country_table.setStyle(TableStyle(table_styles))

    story.append(country_table)
    story.append(Spacer(1, 10))

    # Блок подписи
    sig_raw = str(get_field(app_data, "signature_data", ""))
    sig_img_bytes = decode_base64_image(sig_raw)
    decl_date = str(get_field(app_data, "declaration_date", "")).strip()

    if sig_img_bytes:
        sig_cell = RLImage(sig_img_bytes, width=120, height=45)
    else:
        sig_cell = Paragraph("<i>[ Электронная подпись отсутствует ]</i>", body_style)

    sig_table_data = [
        [
            Paragraph(f"<b>Data / Date / Дата:</b><br/>{decl_date or '____________________'}", body_style),
            sig_cell,
            Paragraph(f"<b>{full_name}</b>", body_style),
        ],
        [
            "",
            Paragraph("<font size=6 color='#666'>(asmens parašas / signature / подпись)</font>", sub_title_style),
            Paragraph("<font size=6 color='#666'>(vardas, pavardė / name, family name / имя, фамилия)</font>", sub_title_style),
        ]
    ]

    sig_table = Table(sig_table_data, colWidths=[150, 195, 200])
    sig_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
        ("ALIGN", (1, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))

    story.append(KeepTogether([sig_table]))

    doc.build(story)
    logger.info(f"✅ Бланк 48 стран сгенерирован: {output_path}")
    return output_path

# ---------------------------------------------------------------------------
# 2. Генерация сводного досье на ВНЖ (MIGRIS досье со всеми 14 разделами)
# ---------------------------------------------------------------------------

def generate_dossier_pdf(app_data: Any, output_path: str) -> str:
    """
    Генерирует сводную анкету-досье на ВНЖ Литвы (MIGRIS)
    со всеми 14 пунктами для рекрутера и HR-менеджера.
    """
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=26,
        rightMargin=26,
        topMargin=22,
        bottomMargin=22,
    )

    styles = getSampleStyleSheet()

    h1 = ParagraphStyle(
        "H1",
        fontName=ACTIVE_FONT,
        fontSize=12,
        leading=15,
        alignment=0,
        textColor=colors.HexColor("#1e3a8a"),
    )

    h2 = ParagraphStyle(
        "H2",
        fontName=ACTIVE_FONT,
        fontSize=9.5,
        leading=12,
        textColor=colors.HexColor("#0f172a"),
    )

    cell_lbl = ParagraphStyle(
        "CLabel",
        fontName=ACTIVE_FONT,
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#475569"),
    )

    cell_val = ParagraphStyle(
        "CVal",
        fontName=ACTIVE_FONT,
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#0f172a"),
    )

    story = []

    # Шапка анкеты
    app_id = get_field(app_data, "id", "")
    created_at = get_field(app_data, "created_at", "")
    created_str = created_at.strftime("%Y-%m-%d %H:%M") if hasattr(created_at, "strftime") else str(created_at)[:16]

    story.append(Paragraph(
        "<b>Анкета Вопросов на ВНЖ</b>",
        h1
    ))
    story.append(Paragraph(
        f"<font color='#64748b' size=7.5>ID Заявки: <b>№{app_id}</b> / Дата подачи: <b>{created_str}</b></font>",
        cell_lbl
    ))
    story.append(Spacer(1, 10))

    # Раздел 1: Личные данные
    fee_tier = get_field(app_data, "fee_tier", "standard_160")
    fee_text = (
        "Обычный порядок — 160 € (рассмотрение 3 месяца)"
        if fee_tier == "standard_160"
        else "Срочный порядок — 320 € (рассмотрение 45 дней)"
    )

    full_name = get_field(app_data, "full_name", "")
    phone = get_field(app_data, "phone", "")
    email = get_field(app_data, "email", "")
    birth_date = get_field(app_data, "birth_date", "")
    birth_country = get_field(app_data, "birth_country", "")
    birth_city = get_field(app_data, "birth_city", "")
    birth_citizenship = get_field(app_data, "birth_citizenship", "")
    previous_citizenship = get_field(app_data, "previous_citizenship", "") or "Нет"
    marital_status = get_field(app_data, "marital_status", "")
    marital_date = get_field(app_data, "marital_status_date", "")
    departure_address = get_field(app_data, "departure_address", "")

    sec1_data = [
        [
            Paragraph("<b>Тариф пошлины:</b>", cell_lbl),
            Paragraph(f"<b>{fee_text}</b>", cell_val),
        ],
        [
            Paragraph("<b>ФИО кандидата:</b>", cell_lbl),
            Paragraph(f"<b>{full_name}</b>", cell_val),
        ],
        [
            Paragraph("<b>Телефон / Email:</b>", cell_lbl),
            Paragraph(f"{phone} • {email}", cell_val),
        ],
        [
            Paragraph("<b>Дата и место рождения:</b>", cell_lbl),
            Paragraph(f"{birth_date}, {birth_country}, г. {birth_city}", cell_val),
        ],
        [
            Paragraph("<b>Гражданство:</b>", cell_lbl),
            Paragraph(f"При рождении: <b>{birth_citizenship}</b> • Предыдущее: {previous_citizenship}", cell_val),
        ],
        [
            Paragraph("<b>Семейное положение:</b>", cell_lbl),
            Paragraph(f"{marital_status.upper() if marital_status else '—'} (дата регистрации: {marital_date or '—'})", cell_val),
        ],
        [
            Paragraph("<b>Адрес в стране выезда:</b>", cell_lbl),
            Paragraph(str(departure_address), cell_val),
        ],
    ]

    t1 = Table(sec1_data, colWidths=[160, 380])
    t1.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))

    story.append(Paragraph("<b>1. Личные и адресные данные заявителя</b>", h2))
    story.append(Spacer(1, 4))
    story.append(t1)
    story.append(Spacer(1, 10))

    # Раздел 2: Адреса за последние 10 лет
    addresses_raw = get_field(app_data, "addresses_10yr", [])
    addresses_list = []
    if isinstance(addresses_raw, str):
        try:
            addresses_list = json.loads(addresses_raw)
        except Exception:
            addresses_list = []
    elif isinstance(addresses_raw, list):
        addresses_list = addresses_raw

    addr_rows = [
        [
            Paragraph("<b>Период проживания (с - по)</b>", cell_lbl),
            Paragraph("<b>Точный адрес проживания</b>", cell_lbl),
        ]
    ]

    for a in addresses_list:
        if isinstance(a, dict):
            p_from = a.get("period_from", "")
            p_to = a.get("period_to", "")
            addr = a.get("address", "")
            if p_from or addr:
                addr_rows.append([
                    Paragraph(f"{p_from} — {p_to or 'по наст. вр.'}", cell_val),
                    Paragraph(str(addr), cell_val),
                ])

    if len(addr_rows) == 1:
        addr_rows.append([
            Paragraph("—", cell_val),
            Paragraph("Совпадает с адресом страны выезда", cell_val),
        ])

    t_addr = Table(addr_rows, colWidths=[160, 380])
    t_addr.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))

    story.append(Paragraph("<b>2. Фактические места жительства за последние 10 лет</b>", h2))
    story.append(Spacer(1, 4))
    story.append(t_addr)
    story.append(Spacer(1, 10))

    # Раздел 3: Образование и Опыт работы
    edu_name = get_field(app_data, "education_name", "")
    edu_year = get_field(app_data, "education_year", "")
    edu_spec = get_field(app_data, "education_specialty", "")

    works_raw = get_field(app_data, "work_experience", [])
    works_list = []
    if isinstance(works_raw, str):
        try:
            works_list = json.loads(works_raw)
        except Exception:
            works_list = []
    elif isinstance(works_raw, list):
        works_list = works_raw

    work_rows = [
        [
            Paragraph("<b>Компания / Страна</b>", cell_lbl),
            Paragraph("<b>Период работы</b>", cell_lbl),
            Paragraph("<b>Должность</b>", cell_lbl),
        ]
    ]

    for w in works_list:
        if isinstance(w, dict):
            company = w.get("company", "")
            period = w.get("period", "")
            pos = w.get("position", "")
            if company or pos:
                work_rows.append([
                    Paragraph(f"<b>{company}</b>", cell_val),
                    Paragraph(str(period), cell_val),
                    Paragraph(str(pos), cell_val),
                ])

    if len(work_rows) == 1:
        work_rows.append([
            Paragraph("Не указано", cell_val),
            Paragraph("—", cell_val),
            Paragraph("Водитель-международник CE", cell_val),
        ])

    t_work = Table(work_rows, colWidths=[180, 160, 200])
    t_work.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))

    story.append(Paragraph("<b>3. Образование и профессиональный опыт водителя</b>", h2))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        f"<b>Образование:</b> {edu_name or 'Среднее / Средне-специальное'} • Год: <b>{edu_year or '—'}</b> • Специальность: <b>{edu_spec or 'Водитель автомобиля'}</b>",
        cell_val
    ))
    story.append(Spacer(1, 4))
    story.append(t_work)
    story.append(Spacer(1, 10))

    # Раздел 4: Миграционная безопасность
    lost_cit = get_field(app_data, "lost_citizenship", False)
    lost_det = get_field(app_data, "lost_citizenship_details", "")
    lith_acq = get_field(app_data, "lithuania_acquaintances", "") or "Нет"
    had_visas = get_field(app_data, "had_visas_5yr", False)
    had_ref = get_field(app_data, "had_visa_refusals", False)
    ref_det = get_field(app_data, "visa_refusals_details", "")
    asyl = get_field(app_data, "applied_for_asylum", False)
    asyl_c = get_field(app_data, "asylum_country", "")

    # Сводка посещенных стран из реестра 48 стран
    dossier_visited_map = {}
    v_raw = get_field(app_data, "visited_countries", {})
    if isinstance(v_raw, str):
        try:
            dossier_visited_map = json.loads(v_raw)
        except Exception:
            dossier_visited_map = {}
    elif isinstance(v_raw, dict):
        dossier_visited_map = v_raw

    visited_summary = []
    for item in OFFICIAL_COUNTRIES:
        cid_str = str(item["id"])
        cid_int = item["id"]
        if (cid_str in dossier_visited_map) or (cid_int in dossier_visited_map):
            c_info = dossier_visited_map.get(cid_str) if cid_str in dossier_visited_map else dossier_visited_map.get(cid_int)
            p_text = ""
            if isinstance(c_info, str):
                p_text = c_info.strip()
            elif isinstance(c_info, dict):
                p_text = c_info.get("dates") or c_info.get("period") or ""
            p_suffix = f" (период: {p_text})" if p_text else ""
            visited_summary.append(f"<b>{item['ru']}</b>{p_suffix}")

    mig_visited_text = ", ".join(visited_summary) if visited_summary else "Ни одной страны не посещалось (подтверждено заявителем)"

    mig_data = [
        [
            Paragraph("<b>Посещение 48 стран (MIGRIS):</b>", cell_lbl),
            Paragraph(mig_visited_text, cell_val),
        ],
        [
            Paragraph("<b>Утрата гражданства:</b>", cell_lbl),
            Paragraph(f"ДА ({lost_det})" if lost_cit else "НЕТ", cell_val),
        ],
        [
            Paragraph("<b>Родственники / знакомые в Литве:</b>", cell_lbl),
            Paragraph(str(lith_acq), cell_val),
        ],
        [
            Paragraph("<b>Шенгенские визы за 5 лет:</b>", cell_lbl),
            Paragraph("Имелись шенгенские визы" if had_visas else "Не было", cell_val),
        ],
        [
            Paragraph("<b>Отказы в визах / ВНЖ:</b>", cell_lbl),
            Paragraph(f"ДА ({ref_det})" if had_ref else "НЕТ (отказов не было)", cell_val),
        ],
        [
            Paragraph("<b>Прошение об убежище:</b>", cell_lbl),
            Paragraph(f"ДА (страна: {asyl_c})" if asyl else "НЕТ (не подавал)", cell_val),
        ],
    ]

    t_mig = Table(mig_data, colWidths=[180, 360])
    t_mig.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))

    story.append(Paragraph("<b>4. Миграционная история и благонадёжность</b>", h2))
    story.append(Spacer(1, 4))
    story.append(t_mig)
    story.append(Spacer(1, 10))

    # Раздел 5: Подпись и дата
    sig_raw = str(get_field(app_data, "signature_data", ""))
    sig_img_bytes = decode_base64_image(sig_raw)
    decl_date = str(get_field(app_data, "declaration_date", "")).strip()

    if sig_img_bytes:
        sig_cell = RLImage(sig_img_bytes, width=120, height=45)
    else:
        sig_cell = Paragraph("<i>[ Цифровая подпись отсутствует ]</i>", cell_lbl)

    sig_block = [
        [
            Paragraph(f"<b>Дата подачи анкеты:</b> {decl_date or created_str}", cell_val),
            sig_cell,
            Paragraph(f"<b>{full_name}</b><br/><font size=6 color='#64748b'>Личная цифровая подпись соискателя</font>", cell_val),
        ]
    ]

    t_sig = Table(sig_block, colWidths=[180, 160, 200])
    t_sig.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))

    story.append(KeepTogether([
        Paragraph("<b>5. Заверение данных и цифровая подпись</b>", h2),
        Spacer(1, 4),
        t_sig
    ]))

    doc.build(story)
    logger.info(f"✅ Сводное досье MIGRIS сгенерировано: {output_path}")
    return output_path
