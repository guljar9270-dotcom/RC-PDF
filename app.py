import io
import os
import re
import random
import base64
import requests
import segno
from xml.sax.saxutils import escape
from flask import Flask, request, jsonify, Response, send_file
from PIL import Image

app = Flask(__name__)

# API Configurations (NEW + OLD dono)
RC_API_URL_NEW = "https://rcdetails.netlify.app/api/rc"   # param: rc_number
RC_API_URL_OLD = "https://vahanapi.vk177384.workers.dev/"  # param: vehicle_no
IMG_API_URL = "https://www.allimagetools.com/api/html-to-image"
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "template.html")


class MaskedDataError(ValueError):
    """rcdetails API ne masked data diya — masked PDF kabhi print nahi hoga."""
    pass


def normalize_new_api(payload: dict) -> dict:
    """Nayi API (rcdetails.netlify.app) ka response purane shape me badlo"""
    d = payload.get("data", payload) if isinstance(payload, dict) else {}
    g = lambda *keys: next((str(d.get(k)).strip() for k in keys if d.get(k) not in (None, "")), "")
    rto_full = g("rto")  # e.g. "HARYANA HEAD OFFICE CHD, Haryana"
    if "," in rto_full:
        state = rto_full.split(",")[-1].strip().title() or "India"
    else:
        state = (rto_full or "India").strip() or "India"
    return {
        "rtoData": {"statename": state},
        "regNo": g("reg_no"),
        "regDate": g("registration_date"),
        "insuranceUpto": g("insurance_upto", "insurance_expiry"),
        "chassis": g("chassis_number"),
        "engine": g("engine_number"),
        "owner": g("owner_name"),
        "ownerFatherName": g("father_name"),
        "presentAddress": g("current_address"),
        "permAddress": g("permanent_address"),
        "fuelType": g("fuel_type"),
        "vehicleClass": g("category_description", "vehicle_class"),
        "manufacturer": g("maker_description"),
        "vehicle": g("maker_model"),
        "seatCapacity": g("seating_capacity") or "5",
        "unladenWeight": g("unladen_weight") or "1500",
        "cubicCapacity": g("cubic_capacity"),
        "manufacturerMonthYear": g("manufactured_month_year"),
        "regAuthority": rto_full,
    }


def _mask_reason(value, field: str) -> str:
    """Ek field me masking hai ya nahi — '*' ya 'XXXX' mile to reason wapas."""
    v = str(value or "")
    if "*" in v:
        return f"{field} me '*' masking hai"
    if "XXXX" in v.upper():
        return f"{field} me 'XXXX' masking hai"
    if "•••" in v or "●●●" in v:
        return f"{field} masked hai"
    return ""


def check_mask_new(d: dict) -> str:
    """rcdetails API ke critical fields check karo (owner/chassis/engine)."""
    for field in ("owner_name", "chassis_number", "engine_number"):
        r = _mask_reason(d.get(field, ""), field)
        if r:
            return r
    return ""


def check_mask_old(r: dict) -> str:
    """vahan API ke critical fields check karo (owner/chassis/engine)."""
    for field in ("owner", "chassis", "engine"):
        rr = _mask_reason(r.get(field, ""), field)
        if rr:
            return rr
    return ""


def fetch_rc_data(vehicle_no: str) -> dict:
    # 1) NAYI API pehle (rcdetails.netlify.app)
    new_err = None
    try:
        resp = requests.get(RC_API_URL_NEW, params={"rc_number": vehicle_no}, timeout=25)
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        if isinstance(payload, dict) and payload.get("status") == "success" and data.get("reg_no"):
            reason = check_mask_new(data)
            if reason:
                # SART: mask data aaya to PRINT FAIL — fallback nahi, seedha error
                raise MaskedDataError(
                    f"MASKED DATA from rcdetails API ({reason}) — PRINT FAIL, unmasked data nahi mila"
                )
            # Unmask data aaya to isi se PDF print hoga
            return normalize_new_api(payload)
        new_err = payload.get("message", "no data") if isinstance(payload, dict) else "no data"
    except MaskedDataError:
        raise  # mask -> fail fast, purani API par mat jao
    except Exception as exc:
        new_err = exc
    # 2) PURANI API fallback (sirf jab nayi me data hi nahi mila / error aaya)
    last_err = new_err
    for _ in range(2):  # 2 baar retry
        try:
            resp = requests.get(RC_API_URL_OLD, params={"vehicle_no": vehicle_no}, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            if data.get("statusCode") == 200 and "response" in data:
                reason = check_mask_old(data["response"])
                if reason:
                    raise MaskedDataError(
                        f"MASKED DATA ({reason}) — PRINT FAIL, unmasked data nahi mila"
                    )
                return data["response"]
            last_err = f"old API: no data (new API: {new_err})"
        except MaskedDataError:
            raise
        except requests.HTTPError as exc:
            raise exc
        except Exception as exc:
            last_err = f"{exc} (new API: {new_err})"
    raise ValueError(f"No data found for vehicle {vehicle_no!r} ({last_err})")


def mfg_month_year(raw: str) -> str:
    if not raw:
        return ""
    return raw


def extract_state(rto_data: dict) -> str:
    if not rto_data:
        return "India"
    return rto_data.get("statename", "India").strip()


# Sabhi Indian states / UTs ke RTO code — state name se code nikalne ke liye
STATE_NAME_TO_CODE = {
    "andaman and nicobar islands": "AN",
    "andhra pradesh": "AP",
    "arunachal pradesh": "AR",
    "assam": "AS",
    "bihar": "BR",
    "chandigarh": "CH",
    "chhattisgarh": "CG",
    "dadra and nagar haveli and daman and diu": "DD",
    "dadra and nagar haveli": "DN",
    "daman and diu": "DD",
    "delhi": "DL",
    "national capital territory of delhi": "DL",
    "goa": "GA",
    "gujarat": "GJ",
    "haryana": "HR",
    "himachal pradesh": "HP",
    "jammu and kashmir": "JK",
    "jammu & kashmir": "JK",
    "jharkhand": "JH",
    "karnataka": "KA",
    "kerala": "KL",
    "ladakh": "LA",
    "lakshadweep": "LD",
    "madhya pradesh": "MP",
    "maharashtra": "MH",
    "manipur": "MN",
    "meghalaya": "ML",
    "mizoram": "MZ",
    "nagaland": "NL",
    "odisha": "OD",
    "orissa": "OD",
    "puducherry": "PY",
    "pondicherry": "PY",
    "punjab": "PB",
    "rajasthan": "RJ",
    "sikkim": "SK",
    "tamil nadu": "TN",
    "telangana": "TS",
    "tripura": "TR",
    "uttar pradesh": "UP",
    "uttarakhand": "UK",
    "uttaranchal": "UK",
    "west bengal": "WB",
}


def extract_state_code(regn_no: str, rto_data: dict) -> str:
    """RC number se state code nikaalo: HR26DQ1234 -> HR, 22BH1234AA -> BH."""
    rn = (regn_no or "").strip().upper().replace(" ", "").replace("-", "")
    # 1) Bharat series: 22BH1234AA -> BH
    m = re.match(r"^\d{2}BH", rn)
    if m:
        return "BH"
    # 2) Normal series: HR26DQ1234 -> HR, DL1CAA1234 -> DL, BR01AB1234 -> BR
    m = re.match(r"^([A-Z]{2})", rn)
    if m:
        return m.group(1)
    # 3) API ke rtoCode se: "HR-26" -> HR
    if isinstance(rto_data, dict):
        rto_code = str(rto_data.get("rtoCode", "") or "").strip().upper()
        m = re.match(r"^([A-Z]{2})", rto_code)
        if m:
            return m.group(1)
        # 4) State full name se map: "Haryana" -> HR
        state_name = str(rto_data.get("statename", "") or "").strip().lower()
        if state_name in STATE_NAME_TO_CODE:
            return STATE_NAME_TO_CODE[state_name]
    return "RJ"  # last resort — purana template value


def card_issue_date(regn_dt: str) -> str:
    """Convert DD/MM/YYYY or D/M/YYYY to MM-YYYY"""
    if not regn_dt:
        return ""
    parts = regn_dt.split("/")
    if len(parts) == 3:
        month = parts[1].zfill(2)
        return f"{month}-{parts[2]}"
    return regn_dt


def format_date_to_card(date_str: str) -> str:
    """Converts D/M/YYYY to DD-MMM-YYYY format matching template placeholders"""
    if not date_str:
        return ""
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    parts = date_str.split("/")
    if len(parts) == 3:
        try:
            day = parts[0].zfill(2)
            month_idx = int(parts[1]) - 1
            year = parts[2]
            if 0 <= month_idx < 12:
                return f"{day}-{months[month_idx]}-{year}"
        except Exception:
            pass
    return date_str


def split_address(address_str: str, max_chars: int = 35) -> tuple:
    """Splits address into two lines seamlessly without breaking words"""
    if len(address_str) <= max_chars:
        return address_str, ""

    break_idx = address_str.rfind(" ", 0, max_chars)
    if break_idx == -1:
        break_idx = max_chars

    line1 = address_str[:break_idx].strip()
    line2 = address_str[break_idx:].strip()

    if len(line2) > 45:
        line2 = line2[:42] + "..."

    return line1, line2


# Purane static QR ki jagah (template background 1191x1684 me x=622,y=187,106x106).
# Naya QR background image me hi BURN karte hain (CSS overlay hata diya — kisi bhi
# renderer/scale me position kabhi shift nahi hogi).
QR_BG_BOX = (617, 182, 120, 120)  # x, y, w, h (background-image pixels)


def numeric_date_dmy(date_str: str) -> str:
    """D/M/YYYY -> DD-MM-YYYY (QR ke RegDate/ExpiryDate, original format jaisa)"""
    if not date_str:
        return ""
    parts = date_str.strip().replace("/", "-").split("-")
    if len(parts) == 3 and parts[2].strip().isdigit():
        return f"{parts[0].strip().zfill(2)}-{parts[1].strip().zfill(2)}-{parts[2].strip()}"
    return date_str.strip()


def qr_payload_xml(regn_no, chassis, engine_no, owner_name, father_name,
                   address, reg_date, expiry_date) -> str:
    """Original RC jaisa PrintLetterBarcodeData XML — scan par sab data aayega"""
    q = lambda v: escape(str(v or ""), {'"': "&quot;"})
    return (
        '<?xml version="1.0"?>\n'
        "<root><book><PrintLetterBarcodeData"
        f' RegNo="{q(regn_no)}"'
        f' ChassisNo="{q(chassis)}"'
        f' EngineNo="{q(engine_no)}"'
        f' OwnerName="{q(owner_name)}"'
        f' FatherName="{q(father_name)}"'
        f' Address="{q(address)}"'
        f' RegDate="{q(reg_date)}"'
        f' ExpiryDate="{q(expiry_date)}"'
        "/></book></root>"
    )


def make_qr_png(payload: str) -> bytes:
    """Payload ka scannable QR (PNG bytes) banao — error L taaki modules bade/crisp rahen"""
    qr = segno.make(payload, error="l")
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=4, border=2, dark="black", light="white")
    return buf.getvalue()


def burn_qr_into_background(html: str, qr_png: bytes) -> str:
    """Template background image me purane QR par safed box + naya QR chipkao."""
    m = re.search(
        r'(<img class="bi[^>]*src="data:image/\w+;base64,)([A-Za-z0-9+/=]+)(")',
        html,
    )
    if not m:
        return html
    bg = Image.open(io.BytesIO(base64.b64decode(m.group(2)))).convert("RGB")
    qx, qy, qw, qh = QR_BG_BOX
    white = Image.new("RGB", (qw, qh), "white")
    bg.paste(white, (qx, qy))
    code = Image.open(io.BytesIO(qr_png)).convert("RGB")
    code = code.resize((qw - 8, qh - 8), Image.NEAREST)
    bg.paste(code, (qx + 4, qy + 4))
    out = io.BytesIO()
    bg.save(out, format="PNG")
    new_b64 = base64.b64encode(out.getvalue()).decode()
    return html[: m.start(2)] + new_b64 + html[m.end(2):]


def build_html(data: dict) -> str:
    with open(TEMPLATE, "r", encoding="utf-8") as f:
        html = f.read()

    rto_data      = data.get("rtoData", {})
    regn_no       = data.get("regNo", "").strip()

    raw_reg_date  = data.get("regDate", "").strip()
    regn_dt       = format_date_to_card(raw_reg_date)

    raw_expiry    = data.get("insuranceUpto", "").strip()
    validity      = format_date_to_card(raw_expiry)

    chassis       = data.get("chassis", "").replace("~", " ").strip()
    engine_no     = data.get("engine", "").strip()
    owner_name    = data.get("owner", "").strip()
    father_name   = data.get("ownerFatherName", "").strip()
    if father_name.upper() == "NA" or not father_name:
        father_name = ""

    # Pick the longer of present and permanent address
    present_addr  = data.get("presentAddress", "").strip()
    perm_addr     = data.get("permAddress", "").strip()
    full_address  = present_addr if len(present_addr) >= len(perm_addr) else perm_addr

    # Split into Line 1 and Line 2
    addr_line1, addr_line2 = split_address(full_address, max_chars=35)

    fuel          = data.get("fuelType", "").strip().upper()
    norms         = "BHARAT STAGE IV"
    veh_cat       = data.get("vehicleClass", "").strip()
    maker         = data.get("manufacturer", "").strip()
    model         = data.get("vehicle", "").strip()
    color         = "WHITE"
    body_type     = "SALOON"

    seat_cap      = str(data.get("seatCapacity", "5")).strip()
    unld_wt       = str(data.get("unladenWeight", "1500")).strip()
    cubic_cap     = str(data.get("cubicCapacity", "")).strip()
    no_cyl        = "4"

    mfg_my        = mfg_month_year(data.get("manufacturerMonthYear", ""))
    reg_authority = data.get("regAuthority", "").strip()
    issue_date    = card_issue_date(raw_reg_date)
    state_name    = extract_state(rto_data)
    state_code    = extract_state_code(regn_no, rto_data)

    # Core Replacements
    html = html.replace(">Government of Rajasthan<",   f">Government of {state_name}<")
    html = html.replace(">RJ<",                        f">{state_code}<")
    html = html.replace(">RJ06SQ4302<",                f">{regn_no}<")
    html = html.replace(">27-Apr-2011<",               f">{regn_dt}<")
    html = html.replace(">26-Apr-2026<",               f">{validity}<")
    html = html.replace(">MD626AG45B1C19003<",         f">{chassis}<")
    html = html.replace(">064CB1121025<",              f">{engine_no}<")
    html = html.replace(">SH HAMID KHAN<",             f">{owner_name}<")
    html = html.replace(">UMAID KHA KAYAMKHANI<",      f">{father_name}<")

    # BULLETPROOF ADDRESS LOOKUP:
    html = re.sub(
        r'(ff1 fs2 fc0 sc0 ls0 ws0">), 311001(<)',
        lambda m: m.group(1) + addr_line1 + m.group(2),
        html
    )

    if addr_line2:
        pattern = r'(_address_line_placeholder_match_)?(ff1 fs2 fc0 sc0 ls0 ws0">' + re.escape(addr_line1) + r'</div>\s*<div class="[^"]*ff1 fs2 fc0 sc0 ls0 ws0">)</div>'
        html = re.sub(
            pattern,
            r'\2' + addr_line2 + r'</div>',
            html,
            count=1
        )

    html = html.replace(">PETROL<",                    f">{fuel}<")
    html = html.replace(">BHARAT STAGE II<",           f">{norms}<")
    html = html.replace(">VEHICLE CLASS : TWO WHEELER(NT)<",
                        f">VEHICLE CLASS : {veh_cat}<")
    html = html.replace(">TVS MOTOR COMPANY LTD<",     f">{maker}<")
    html = html.replace(">TVS WEGO<",                  f">{model}<")
    html = html.replace(">BROWN<",                     f">{color}<")
    html = html.replace(">SOLO<",                      f">{body_type}<")
    html = html.replace(">110.00<",                    f">{cubic_cap}<")
    html = html.replace(">No of Cylinders : 1<",       f">No of Cylinders : {no_cyl}<")
    html = html.replace(">4/2011<",                    f">{mfg_my}<")
    html = html.replace(">BHILWARA DTO, Rajasthan<",   f">{reg_authority}<")
    html = html.replace(">Card Issue Date (04-2011)<",
                        f">Card Issue Date ({issue_date})<")

    html = re.sub(
        r'(Seating in all Capacity</div>.*?ff1.*?>)2(<)',
        lambda m: m.group(1) + seat_cap + m.group(2),
        html, flags=re.DOTALL
    )
    html = re.sub(
        r'(Unladen Weight Kg</div>.*?ff1.*?>)110(<)',
        lambda m: m.group(1) + unld_wt + m.group(2),
        html, flags=re.DOTALL
    )

    # Fresh QR: background image me purane QR par us RC ka data-QR burn karo.
    # QR fail ho jaye to bhi PDF banega (tab purana QR dikhega).
    try:
        qr_payload = qr_payload_xml(
            regn_no, chassis, engine_no, owner_name, father_name, full_address,
            numeric_date_dmy(raw_reg_date), numeric_date_dmy(raw_expiry),
        )
        html = burn_qr_into_background(html, make_qr_png(qr_payload))
    except Exception:
        pass
    return html


def random_headers() -> dict:
    ua_templates = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{v}.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{v}.0.0.0 Safari/537.36",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{v}.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Linux; Android {a}; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{v}.0.0.0 Mobile Safari/537.36",
    ]
    chrome_ver = random.randint(120, 137)
    android_ver = random.randint(10, 15)
    ua = random.choice(ua_templates).format(v=chrome_ver, a=android_ver)
    return {
        "accept": "*/*",
        "content-type": "application/json",
        "origin": "https://www.allimagetools.com",
        "referer": "https://www.allimagetools.com/html-to-image",
        "user-agent": ua,
    }


def html_to_image(html: str) -> bytes:
    """Convert HTML to PNG image using AllImageTools API Made by Aarabh"""
    payload = {
        "html": html,
        "width": 894,
        "height": 1264,
        "isMobile": False,
        "fullPage": True,
        "format": "png",
        "quality": 90,
        "scale": 3,
        "darkMode": False,
        "delay": 0,
        "customCss": "",
        "hideElements": "",
    }
    headers = random_headers()
    resp = requests.post(IMG_API_URL, json=payload, headers=headers, timeout=60)
    resp.raise_for_status()
    b64 = resp.json().get("image")
    if not b64:
        raise ValueError("AllImageTools API did not return a base64 image")
    b64_clean = re.sub(r"^data:image/\w+;base64,", "", b64)
    return base64.b64decode(b64_clean)


def image_to_pdf(img_bytes: bytes) -> bytes:
    """Convert a PNG image to a single-page PDF using Pillow"""
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    pdf_buf = io.BytesIO()
    img.save(pdf_buf, "PDF")
    return pdf_buf.getvalue()


def get_vehicle_no(*candidates) -> str:
    """Query param ya path param se RC number nikaalo + clean karo."""
    for c in candidates:
        if not c:
            continue
        v = str(c).strip().upper()
        # /HR26DQ1234.pdf jaise URL se .PDF extension hata do
        if v.lower().endswith(".pdf"):
            v = v[:-4]
        # Space / hyphen hatao: "HR 26 DQ 1234" -> "HR26DQ1234"
        v = re.sub(r"[^A-Z0-9]", "", v)
        if v:
            return v
    return ""


RESERVED_PATHS = {"", "rc", "rcimg", "rchtml", "favicon.ico", "robots.txt",
                  "faviconico", "robotstxt", "favicon", "robots"}


def is_valid_rc(vehicle: str) -> bool:
    """Halki-phulki RC validation taaki /favicon.ico jaise route PDF me na ghuse."""
    if not vehicle or len(vehicle) < 4 or len(vehicle) > 13:
        return False
    if vehicle.lower() in RESERVED_PATHS:
        return False
    # Sirf A-Z 0-9 allowed (cleaning ke baad)
    if not re.fullmatch(r"[A-Z0-9]+", vehicle):
        return False
    return True


def generate_pdf_response(vehicle: str):
    """Ek RC number ka direct PDF download response banao."""
    try:
        data = fetch_rc_data(vehicle)
    except MaskedDataError as exc:
        return jsonify({"error": str(exc), "masked": True}), 422
    except requests.HTTPError as exc:
        return jsonify({"error": f"RC API error: {exc}"}), 502
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": f"Failed to fetch RC data: {exc}"}), 500

    try:
        html = build_html(data)
    except Exception as exc:
        return jsonify({"error": f"Template error: {exc}"}), 500

    try:
        img_bytes = html_to_image(html)
    except Exception as exc:
        return jsonify({"error": f"Image generation failed: {exc}"}), 500

    try:
        pdf_bytes = image_to_pdf(img_bytes)
    except Exception as exc:
        return jsonify({"error": f"PDF conversion failed: {exc}"}), 500

    # Seedha browser mein file bhej rahe hain (No tmpfiles redirect)
    pdf_io = io.BytesIO(pdf_bytes)
    pdf_io.seek(0)
    return send_file(
        pdf_io,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"RC_{vehicle}.pdf"
    )


@app.route("/rc")
def rc_pdf():
    # 1) ?vehicle=XXX (purana tarika - backward compatible)
    vehicle = get_vehicle_no(request.args.get("vehicle", ""))
    if not vehicle:
        return jsonify({"error": "vehicle parameter required"}), 400

    return generate_pdf_response(vehicle)


@app.route("/rc/<vehicle>")
def rc_pdf_by_path(vehicle):
    """Naya tarika: /rc/HR26DQ1234 -> direct us RC ka PDF download"""
    clean = get_vehicle_no(vehicle)
    if not clean or not is_valid_rc(clean):
        return jsonify({"error": "valid RC number required in URL, e.g. /rc/HR26DQ1234"}), 400
    return generate_pdf_response(clean)


@app.route("/rcimg")
def rc_image():
    vehicle = get_vehicle_no(request.args.get("vehicle", ""))
    if not vehicle:
        return jsonify({"error": "vehicle parameter required"}), 400

    try:
        data = fetch_rc_data(vehicle)
    except requests.HTTPError as exc:
        return jsonify({"error": f"RC API error: {exc}"}), 502
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": f"Failed to fetch RC data: {exc}"}), 500

    try:
        html = build_html(data)
    except Exception as exc:
        return jsonify({"error": f"Template error: {exc}"}), 500

    try:
        img_bytes = html_to_image(html)
    except Exception as exc:
        return jsonify({"error": f"Image generation failed: {exc}"}), 500

    # Seedha browser mein image bhej rahe hain (No tmpfiles redirect)
    img_io = io.BytesIO(img_bytes)
    img_io.seek(0)
    return send_file(
        img_io, 
        mimetype="image/png", 
        as_attachment=True, 
        download_name=f"RC_{vehicle}.png"
    )


@app.route("/rcimg/<vehicle>")
def rc_image_by_path(vehicle):
    """Naya tarika: /rcimg/HR26DQ1234 -> direct image download"""
    clean = get_vehicle_no(vehicle)
    if not clean or not is_valid_rc(clean):
        return jsonify({"error": "valid RC number required in URL, e.g. /rcimg/HR26DQ1234"}), 400
    try:
        data = fetch_rc_data(clean)
        html = build_html(data)
        img_bytes = html_to_image(html)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": f"Failed: {exc}"}), 500
    img_io = io.BytesIO(img_bytes)
    img_io.seek(0)
    return send_file(
        img_io,
        mimetype="image/png",
        as_attachment=True,
        download_name=f"RC_{clean}.png"
    )


@app.route("/rchtml")
def rc_html():
    vehicle = get_vehicle_no(request.args.get("vehicle", ""))
    if not vehicle:
        return jsonify({"error": "vehicle parameter required"}), 400

    try:
        data = fetch_rc_data(vehicle)
    except requests.HTTPError as exc:
        return jsonify({"error": f"RC API error: {exc}"}), 502
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": f"Failed to fetch RC data: {exc}"}), 500

    try:
        html = build_html(data)
    except Exception as exc:
        return jsonify({"error": f"Template error: {exc}"}), 500

    return Response(html, mimetype="text/html")


@app.route("/rchtml/<vehicle>")
def rc_html_by_path(vehicle):
    """Naya tarika: /rchtml/HR26DQ1234 -> raw HTML"""
    clean = get_vehicle_no(vehicle)
    if not clean or not is_valid_rc(clean):
        return jsonify({"error": "valid RC number required in URL, e.g. /rchtml/HR26DQ1234"}), 400
    try:
        data = fetch_rc_data(clean)
        html = build_html(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": f"Failed: {exc}"}), 500
    return Response(html, mimetype="text/html")


@app.route("/")
def index():
    return (
        "<h2>RC Card PDF Generator - BIZ FACTORY</h2>"
        "<p>Direct PDF download — endpoint ke last me RC number badal ke search karo:</p>"
        "<ul>"
        "<li><code>/HR26DQ1234</code> — Direct PDF Download (sabse short)</li>"
        "<li><code>/rc/HR26DQ1234</code> — Direct PDF Download</li>"
        "<li><code>/rc?vehicle=HR26DQ1234</code> — Direct PDF Download (purana tarika)</li>"
        "<li><code>/rcimg/HR26DQ1234</code> — Direct Image Download</li>"
        "<li><code>/rchtml/HR26DQ1234</code> — Returns raw HTML</li>"
        "</ul>"
    )


# SABSE LAST ME rakho: /HR26DQ1234 -> direct us RC ka PDF download
# (Flask specific routes /rc, /rcimg, /rchtml ko pehle match karega)
@app.route("/<vehicle>")
def direct_rc_pdf(vehicle):
    # /favicon.ico, /robots.txt jaise browser requests ko PDF me mat ghusao
    if vehicle.lower() in RESERVED_PATHS:
        return jsonify({"error": "not found"}), 404
    clean = get_vehicle_no(vehicle)
    if not clean or not is_valid_rc(clean):
        return jsonify({"error": "valid RC number required in URL, e.g. /HR26DQ1234"}), 404
    return generate_pdf_response(clean)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
