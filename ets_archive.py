#!/usr/bin/env python3
"""
ETS Project Archiver & GitHub Documentation Generator
Scansiona i file .knxproj, li organizza per progetto/versione in projects/,
estrae la lista dei componenti, eventuali immagini di copertina e genera
README.md ordinati e pronti per GitHub.
"""

import argparse
import base64
import hashlib
import html
import io
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from zipfile import BadZipFile
try:
    import pyzipper
    ZipFile = pyzipper.AESZipFile
except ImportError:
    from zipfile import ZipFile


VERSION_RE = re.compile(r"^(.+?)[-_ ]+(V\d+(?:\.\d+)*)$", re.IGNORECASE)
COMMENT_START = "<!-- COMMENT_START -->"
COMMENT_END = "<!-- COMMENT_END -->"


def parse_project_name_and_version(filename: str) -> tuple[str, str]:
    stem = Path(filename).stem
    m = VERSION_RE.match(stem)
    if m:
        return m.group(1), m.group(2).upper()
    return stem, "V1"


def version_sort_key(version_str: str) -> tuple:
    nums = re.findall(r"\d+", version_str)
    return tuple(int(n) for n in nums) if nums else (0,)


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def load_catalog_names(outer_zip: ZipFile) -> tuple[dict[str, str], dict[str, str]]:
    """Mappa ProductRefId / Hardware2ProgramRefId -> (Nome prodotto, Codice OrderNumber)."""
    catalog: dict[str, str] = {}
    orders: dict[str, str] = {}
    for name in outer_zip.namelist():
        if name.endswith("/Catalog.xml") or name == "Catalog.xml":
            try:
                root = ET.fromstring(outer_zip.read(name))
                for elem in root.iter():
                    tag = strip_ns(elem.tag)
                    if tag in ("CatalogItem", "Product"):
                        item_id = elem.attrib.get("Id") or elem.attrib.get("ProductRefId")
                        text = elem.attrib.get("Name") or elem.attrib.get("VisibleDescription")
                        if item_id and text:
                            catalog[item_id] = text
                        prod_ref = elem.attrib.get("ProductRefId")
                        if prod_ref and text:
                            catalog[prod_ref] = text
            except Exception:
                pass
        elif name.endswith("/Hardware.xml") or name == "Hardware.xml":
            try:
                root = ET.fromstring(outer_zip.read(name))
                for elem in root.iter():
                    if strip_ns(elem.tag) == "Product":
                        prod_id = elem.attrib.get("Id")
                        text = elem.attrib.get("Text")
                        order = elem.attrib.get("OrderNumber")
                        if prod_id and text and prod_id not in catalog:
                            catalog[prod_id] = text
                        if prod_id and order:
                            orders[prod_id] = order
            except Exception:
                pass
    return catalog, orders


def ets6_derive_password(password: str) -> bytes:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-16-le"),
        b"21.project.ets.knx.org",
        65536,
        32,
    )
    return base64.b64encode(dk)


def read_zip_entry(zf: ZipFile, name: str, password: str | None) -> bytes:
    try:
        return zf.read(name)
    except RuntimeError as e:
        if password and ("encrypted" in str(e).lower() or "password" in str(e).lower()):
            try:
                return zf.read(name, pwd=ets6_derive_password(password))
            except RuntimeError:
                return zf.read(name, pwd=password.encode("utf-8"))
        raise


def extract_project_data(knxproj_path: Path, images_dir: Path, password: str | None = "0000") -> dict:
    """Estrae metadati, immagine di copertina e lista dispositivi da un .knxproj."""
    data = {
        "project_name": knxproj_path.stem,
        "comment": "",
        "cover_image": None,
        "devices": [],
        "error": None,
    }

    try:
        with ZipFile(knxproj_path, "r") as outer_zip:
            catalog, orders = load_catalog_names(outer_zip)
            namelist = outer_zip.namelist()

            # Trova il container del progetto: ETS6 (P-XXXX.zip) o ETS5 (P-XXXX/0.xml)
            inner_zip_names = [n for n in namelist if re.match(r"^P-[^/]+\.zip$", n)]
            project_xml_bytes = None
            zero_xml_bytes = None

            if inner_zip_names:
                try:
                    with ZipFile(io.BytesIO(outer_zip.read(inner_zip_names[0])), "r") as inner_zip:
                        inner_names = inner_zip.namelist()
                        if "project.xml" in inner_names:
                            try:
                                project_xml_bytes = read_zip_entry(inner_zip, "project.xml", password)
                            except RuntimeError:
                                pass
                        for img_name in ("project.jpg", "project.png", "cover.jpg", "cover.png"):
                            if img_name in inner_names:
                                try:
                                    img_bytes = read_zip_entry(inner_zip, img_name, password)
                                    images_dir.mkdir(parents=True, exist_ok=True)
                                    ext = Path(img_name).suffix
                                    out_img = images_dir / f"cover{ext}"
                                    if not out_img.exists():
                                        out_img.write_bytes(img_bytes)
                                    data["cover_image"] = f"images/cover{ext}"
                                except RuntimeError:
                                    pass
                                break
                        if "0.xml" in inner_names:
                            zero_xml_bytes = read_zip_entry(inner_zip, "0.xml", password)
                except RuntimeError as e:
                    if "encrypted" in str(e).lower() or "password" in str(e).lower():
                        data["error"] = "Progetto protetto da password (impossibile estrarre i componenti automaticamente)."
                        return data
                    raise
            else:
                zero_candidates = [n for n in namelist if re.match(r"^P-[^/]+/0\.xml$", n)]
                proj_candidates = [n for n in namelist if re.match(r"^P-[^/]+/project\.xml$", n)]
                if zero_candidates:
                    zero_xml_bytes = outer_zip.read(zero_candidates[0])
                if proj_candidates:
                    project_xml_bytes = outer_zip.read(proj_candidates[0])

            if project_xml_bytes:
                try:
                    proot = ET.fromstring(project_xml_bytes)
                    for elem in proot.iter():
                        if strip_ns(elem.tag) == "ProjectInformation":
                            if elem.attrib.get("Name"):
                                data["project_name"] = elem.attrib["Name"]
                            if elem.attrib.get("Comment"):
                                data["comment"] = elem.attrib["Comment"]
                            break
                except Exception:
                    pass

            if zero_xml_bytes:
                zroot = ET.fromstring(zero_xml_bytes)
                devices = []
                # Attraversa Area -> Line -> DeviceInstance per costruire l'indirizzo individuale
                for area in zroot.iter():
                    if strip_ns(area.tag) != "Area":
                        continue
                    area_addr = area.attrib.get("Address", "?")
                    for line in area:
                        if strip_ns(line.tag) != "Line":
                            continue
                        line_addr = line.attrib.get("Address", "?")
                        for dev in line.iter():
                            if strip_ns(dev.tag) != "DeviceInstance":
                                continue
                            dev_addr = dev.attrib.get("Address", "?")
                            ind_addr = f"{area_addr}.{line_addr}.{dev_addr}"
                            name = dev.attrib.get("Name") or dev.attrib.get("Description") or "Dispositivo senza nome"
                            desc = dev.attrib.get("Description") or dev.attrib.get("Comment") or ""
                            prod_ref = dev.attrib.get("ProductRefId", "")
                            hw_ref = dev.attrib.get("Hardware2ProgramRefId", "")
                            model = catalog.get(prod_ref) or catalog.get(hw_ref) or prod_ref or "-"
                            order_num = orders.get(prod_ref) or "-"
                            devices.append({
                                "address": ind_addr,
                                "name": name.strip(),
                                "order": order_num.strip(),
                                "model": model.strip(),
                                "description": desc.strip().replace("\n", " "),
                            })
                # Ordina per indirizzo individuale numerico
                def addr_key(d):
                    parts = []
                    for p in d["address"].split("."):
                        parts.append(int(p) if p.isdigit() else 999)
                    return tuple(parts)

                devices.sort(key=addr_key)
                data["devices"] = devices

    except BadZipFile:
        data["error"] = "File .knxproj non valido o danneggiato."
    except Exception as exc:
        data["error"] = f"Errore durante la lettura: {exc}"

    return data


def read_existing_comment(readme_path: Path) -> str | None:
    if not readme_path.exists():
        return None
    content = readme_path.read_text(encoding="utf-8")
    if COMMENT_START in content and COMMENT_END in content:
        start = content.index(COMMENT_START) + len(COMMENT_START)
        end = content.index(COMMENT_END)
        return content[start:end].strip()
    return None


def find_existing_image(images_dir: Path) -> str | None:
    if not images_dir.exists():
        return None
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        for f in sorted(images_dir.iterdir()):
            if f.suffix.lower() == ext:
                return f"images/{f.name}"
    return None


def required_license(device_count: int) -> str:
    if device_count <= 5:
        return "Demo / Lite"
    if device_count <= 20:
        return "ETS Lite"
    return "ETS Professional"


def generate_project_readme(
    proj_dir: Path,
    proj_key: str,
    versions: list[dict],
    latest_data: dict,
    latest_filename: str,
) -> str:
    readme_path = proj_dir / "README.md"
    existing_comment = read_existing_comment(readme_path)
    comment_text = (
        existing_comment
        if existing_comment
        else (latest_data["comment"] or "_Aggiungi qui una breve descrizione dell'impianto per il cliente._")
    )

    cover = find_existing_image(proj_dir / "images") or latest_data.get("cover_image")

    lines = [f"# {proj_key}", ""]

    if cover:
        lines.extend([f"![Immagine progetto {proj_key}]({cover})", ""])
    else:
        lines.extend([
            "> 💡 *Per aggiungere un'immagine di anteprima, inserisci un file `.png` o `.jpg` nella cartella `images/`.*",
            "",
        ])

    lines.extend([
        "## Descrizione",
        "",
        COMMENT_START,
        comment_text,
        COMMENT_END,
        "",
        "## Lista Componenti",
        "",
    ])

    if latest_data.get("error"):
        lines.append(f"> ⚠️ {latest_data['error']}")
    elif latest_data["devices"]:
        lic = required_license(len(latest_data["devices"]))
        lines.append(f"Totale dispositivi (ultima versione): **{len(latest_data['devices'])}** — Licenza minima richiesta: **{lic}**\n")
        lines.append("| Indirizzo | Codice Prodotto | Nome | Modello / Prodotto | Note / Descrizione |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for d in latest_data["devices"]:
            order = d.get("order", "-").replace("|", "\\|")
            name = d["name"].replace("|", "\\|")
            model = d["model"].replace("|", "\\|")
            desc = d["description"].replace("|", "\\|") or "-"
            lines.append(f"| `{d['address']}` | `{order}` | {name} | {model} | {desc} |")
    else:
        lines.append("_Nessun dispositivo trovato nel progetto._")

    lines.extend([
        "",
        "## Come importare questo progetto in ETS",
        "",
        "1. **Controlla i codici dei dispositivi** nel tuo impianto e scegli la versione corrispondente nella tabella qui sotto.",
        "2. Clicca sul file `.knxproj` della versione scelta (su GitHub clicca poi sul pulsante **Download raw file** in alto a destra).",
        "3. Apri **ETS** e nella schermata iniziale clicca su **Importa Progetto**.",
        "4. Seleziona il file `.knxproj` scaricato.",
        "5. Se richiesto, inserisci la password del progetto: **`0000`**.",
        "",
        "## Versioni Archiviate (Scegli in base ai dispositivi)",
        "",
        "| Versione | Dispositivi / Codici inclusi | Licenza | File | Data |",
        "| :--- | :--- | :---: | :--- | :--- |",
    ])
    for v in sorted(versions, key=lambda x: version_sort_key(x["version"]), reverse=True):
        v_devs = v.get("data", {}).get("devices", [])
        v_lic = required_license(len(v_devs))
        v_codes = "<br>".join(
            f"`{d.get('order', '-')}` {d['model']}" for d in v_devs
        ) or "_Non disponibile_"
        lines.append(f"| **{v['version']}** | {v_codes} | {v_lic} | [{v['filename']}]({v['filename']}) | {v['mtime']} |")

    lines.append("")
    readme_path.write_text("\n".join(lines), encoding="utf-8")

    # Ritorna prima riga non vuota del commento per l'indice principale
    first_line = next((l.strip() for l in comment_text.splitlines() if l.strip()), "")
    return first_line


def generate_root_readme(root_dir: Path, projects_summary: list[dict]) -> None:
    lines = [
        "# Archivio Progetti ETS (KNX)",
        "",
        "Raccolta ordinata dei progetti ETS per i clienti, con lista dei componenti, immagini e istruzioni passo-passo per il download e l'importazione.",
        "",
        "## Quale progetto devo scaricare?",
        "",
        "Confronta i codici qui sotto in base al **tipo di impianto/valigia** e ai **dispositivi inclusi**:",
        "",
        "| Progetto | Ultima Versione | Componenti | Licenza ETS | Cosa contiene / Differenze |",
        "| :--- | :--- | :---: | :---: | :--- |",
    ]
    for p in sorted(projects_summary, key=lambda x: x["name"].lower()):
        link = f"[{p['name']}](projects/{p['name']}/README.md)"
        desc = p["summary"].replace("|", "\\|")
        lic = required_license(p["device_count"])
        models_preview = ", ".join(p["models"][:3])
        if len(p["models"]) > 3:
            models_preview += f" (+ altri {len(p['models']) - 3})"
        cell_desc = f"{desc}<br><sub>**Dispositivi:** {models_preview}</sub>" if models_preview else desc
        lines.append(f"| {link} | `{p['latest_version']}` | {p['device_count']} | {lic} | {cell_desc} |")

    lines.extend([
        "",
        "### Legenda Licenze ETS",
        "- **Demo / Lite** (fino a 5 dispositivi): apribile anche con **ETS Demo** gratuita.",
        "- **ETS Lite** (6–20 dispositivi): richiede almeno **ETS Lite** (non apribile con la versione Demo).",
        "- **ETS Professional** (oltre 20 dispositivi): richiede **ETS Professional**.",
        "",
        "## Come scaricare e importare un progetto in ETS (Guida Passo-Passo)",
        "",
        "1. **Scegli il progetto** nella tabella sopra e clicca sul suo nome (es. `ED-DOM-HOME`).",
        "2. Nella sezione **Versioni Archiviate** (o nel box di importazione), clicca sul file `.knxproj` più recente (quello più in alto nella lista).",
        "3. Nella pagina che si apre su GitHub, clicca sul pulsante **Download raw file** (icona con la freccia verso il basso in alto a destra) per salvare il file sul tuo PC.",
        "4. Apri **ETS** sul tuo computer.",
        "5. Nella schermata iniziale clicca su **Importa Progetto** (oppure dal menu **Progetti** → **Importa**).",
        "6. Seleziona il file `.knxproj` appena scaricato.",
        "7. Quando ETS chiede la password del progetto, digita **`0000`** e conferma.",
        "",
        "---",
        f"_Ultimo aggiornamento automatico: {datetime.now().strftime('%d/%m/%Y %H:%M')}_",
        "",
    ])
    (root_dir / "README.md").write_text("\n".join(lines), encoding="utf-8")


def generate_github_pages_html(root_dir: Path, projects_summary: list[dict], password: str | None) -> None:
    cards_html = []
    for p_idx, p in enumerate(sorted(projects_summary, key=lambda x: x["name"].lower())):
        name_esc = html.escape(p["name"])
        lic = required_license(p["device_count"])
        lic_cls = "badge-demo" if p["device_count"] <= 5 else ("badge-lite" if p["device_count"] <= 20 else "badge-pro")
        desc_plain = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(p["summary"]))
        cover_html = (
            f'<img src="{html.escape(p["cover_url"])}" alt="{name_esc}" class="card-img">'
            if p.get("cover_url")
            else '<div class="card-img placeholder">KNX / ETS</div>'
        )

        versions_sorted = sorted(p["versions"], key=lambda x: version_sort_key(x["version"]), reverse=True)
        tabs_html = []
        panels_html = []
        for v_idx, v in enumerate(versions_sorted):
            v_devs = v.get("data", {}).get("devices", [])
            v_lic = required_license(len(v_devs))
            v_url = html.escape(f"projects/{p['name']}/{v['filename']}")
            v_ver = html.escape(v["version"])
            active_cls = " active" if v_idx == 0 else ""

            tabs_html.append(
                f'<button type="button" class="v-tab{active_cls}" '
                f'onclick="selectVer({p_idx}, {v_idx})">{v_ver}</button>'
            )

            dev_items = "".join(
                f'<li><span class="code-pill">{html.escape(d.get("order", "-"))}</span>'
                f'<span class="dev-name">{html.escape(d["model"])}</span>'
                f'<span class="dev-addr">{html.escape(d["address"])}</span></li>'
                for d in v_devs
            )
            panel_list = f'<ul class="dev-list">{dev_items}</ul>' if dev_items else "<p>Nessun componente estratto.</p>"

            panels_html.append(f"""
            <div class="v-panel{active_cls}" data-proj="{p_idx}" data-ver="{v_idx}">
              <div class="v-meta">
                <span><strong>{len(v_devs)}</strong> dispositivi &bull; Licenza: <strong>{html.escape(v_lic)}</strong></span>
              </div>
              {panel_list}
              <a class="btn-download" href="{v_url}" download>Scarica {name_esc} ({v_ver})</a>
            </div>""")

        cards_html.append(f"""
        <article class="card" id="proj-{p_idx}">
          <div class="card-media">
            {cover_html}
          </div>
          <div class="card-body">
            <div class="card-top">
              <h2>{name_esc}</h2>
              <span class="badge {lic_cls}">{html.escape(lic)}</span>
            </div>
            <p class="desc">{desc_plain}</p>
            <div class="ver-bar">
              <span class="ver-label">Versione:</span>
              <div class="v-tabs">{''.join(tabs_html)}</div>
            </div>
            {''.join(panels_html)}
          </div>
        </article>
        """)

    pwd_box = (
        f'<div class="pwd-box">Password progetto ETS: <code id="ets-pwd">{html.escape(password)}</code> '
        '<button type="button" onclick="copyPwd(this)">Copia</button></div>'
        if password
        else ""
    )

    page = f"""<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Progetti ETS (KNX) - Area Clienti</title>
  <style>
    :root {{
      --bg: #f1f5f9;
      --card: #ffffff;
      --text: #0f172a;
      --muted: #64748b;
      --primary: #0f766e;
      --primary-hover: #0d5e57;
      --border: #e2e8f0;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    header {{
      background: linear-gradient(135deg, #0f766e, #115e59);
      color: #fff;
      padding: 2rem 1.2rem;
      text-align: center;
    }}
    header h1 {{ margin: 0 0 0.35rem; font-size: 1.85rem; }}
    header p {{ margin: 0; opacity: 0.92; max-width: 680px; margin-inline: auto; font-size: 1rem; }}
    main {{ max-width: 1080px; margin: 1.5rem auto 3rem; padding: 0 1rem; }}
    .guide {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 1.2rem 1.4rem;
      margin-bottom: 1.8rem;
      box-shadow: 0 1px 3px rgba(0,0,0,0.04);
    }}
    .guide-head {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.8rem;
      margin-bottom: 0.9rem;
    }}
    .guide-head h2 {{ margin: 0; font-size: 1.1rem; }}
    .steps {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 0.75rem;
    }}
    .step {{
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.7rem 0.85rem;
      font-size: 0.88rem;
    }}
    .step strong {{ display: block; color: var(--primary); margin-bottom: 0.15rem; }}
    .pwd-box {{
      display: inline-flex;
      align-items: center;
      gap: 0.55rem;
      background: #ecfdf5;
      border: 1px solid #a7f3d0;
      padding: 0.35rem 0.75rem;
      border-radius: 8px;
      font-size: 0.9rem;
    }}
    .pwd-box code {{ font-weight: 700; font-size: 1rem; color: #065f46; }}
    .pwd-box button {{
      border: none;
      background: var(--primary);
      color: #fff;
      padding: 0.25rem 0.6rem;
      border-radius: 6px;
      cursor: pointer;
      font-size: 0.82rem;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(460px, 1fr));
      gap: 1.5rem;
    }}
    @media (max-width: 540px) {{
      .grid {{ grid-template-columns: 1fr; }}
    }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
      box-shadow: 0 2px 8px rgba(15,23,42,0.05);
    }}
    .card-img {{
      width: 100%;
      height: 200px;
      object-fit: cover;
      background: #e2e8f0;
      display: block;
    }}
    .card-img.placeholder {{
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--muted);
      font-weight: 700;
      font-size: 1.2rem;
    }}
    .card-body {{ padding: 1.25rem 1.35rem; display: flex; flex-direction: column; flex: 1; }}
    .card-top {{ display: flex; justify-content: space-between; align-items: center; gap: 0.6rem; }}
    .card-top h2 {{ margin: 0; font-size: 1.25rem; }}
    .badge {{
      font-size: 0.78rem;
      font-weight: 600;
      padding: 0.25rem 0.65rem;
      border-radius: 999px;
      white-space: nowrap;
    }}
    .badge-demo {{ background: #dcfce7; color: #166534; }}
    .badge-lite {{ background: #fef3c7; color: #92400e; }}
    .badge-pro {{ background: #fee2e2; color: #991b1b; }}
    .desc {{ margin: 0.55rem 0 1rem; font-size: 0.93rem; color: #334155; }}
    .ver-bar {{
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.5rem;
      margin-bottom: 0.8rem;
      padding-bottom: 0.7rem;
      border-bottom: 1px solid var(--border);
    }}
    .ver-label {{ font-size: 0.86rem; font-weight: 600; color: var(--muted); }}
    .v-tabs {{ display: flex; flex-wrap: wrap; gap: 0.4rem; }}
    .v-tab {{
      border: 1px solid var(--border);
      background: #f8fafc;
      color: var(--text);
      padding: 0.3rem 0.75rem;
      border-radius: 999px;
      cursor: pointer;
      font-size: 0.85rem;
      font-weight: 600;
      transition: all 0.15s;
    }}
    .v-tab:hover {{ border-color: var(--primary); color: var(--primary); }}
    .v-tab.active {{ background: var(--primary); border-color: var(--primary); color: #fff; }}
    .v-panel {{ display: none; flex-direction: column; flex: 1; }}
    .v-panel.active {{ display: flex; }}
    .v-meta {{ font-size: 0.86rem; color: var(--muted); margin-bottom: 0.6rem; }}
    .dev-list {{
      list-style: none;
      margin: 0 0 1rem;
      padding: 0;
      border: 1px solid var(--border);
      border-radius: 10px;
      background: #f8fafc;
      max-height: 240px;
      overflow-y: auto;
    }}
    .dev-list li {{
      display: flex;
      align-items: center;
      gap: 0.55rem;
      padding: 0.45rem 0.7rem;
      border-bottom: 1px solid var(--border);
      font-size: 0.84rem;
    }}
    .dev-list li:last-child {{ border-bottom: none; }}
    .code-pill {{
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.78rem;
      font-weight: 600;
      background: #e2e8f0;
      color: #0f172a;
      padding: 0.15rem 0.45rem;
      border-radius: 5px;
      white-space: nowrap;
    }}
    .dev-name {{ flex: 1; min-width: 0; }}
    .dev-addr {{ font-family: monospace; font-size: 0.78rem; color: var(--muted); }}
    .btn-download {{
      margin-top: auto;
      display: block;
      text-align: center;
      background: var(--primary);
      color: #fff;
      text-decoration: none;
      font-weight: 600;
      padding: 0.75rem 1rem;
      border-radius: 10px;
      transition: background 0.15s;
    }}
    .btn-download:hover {{ background: var(--primary-hover); }}
    footer {{ text-align: center; color: var(--muted); font-size: 0.85rem; padding: 1rem; }}
  </style>
</head>
<body>
  <header>
    <h1>Progetti ETS (KNX) &mdash; Area Clienti</h1>
    <p>Seleziona il tuo impianto, scegli la versione in base ai codici dei dispositivi che hai nel quadro e scarica il file.</p>
  </header>
  <main>
    <section class="guide">
      <div class="guide-head">
        <h2>Come importare un progetto in ETS</h2>
        {pwd_box}
      </div>
      <div class="steps">
        <div class="step"><strong>1. Controlla i codici</strong>Confronta i codici <code>MTN...</code> con quelli dei tuoi dispositivi e scegli la versione.</div>
        <div class="step"><strong>2. Scarica il file</strong>Clicca sul pulsante verde <em>Scarica</em> per salvare il file <code>.knxproj</code>.</div>
        <div class="step"><strong>3. Importa in ETS</strong>Apri ETS e clicca su <em>Importa Progetto</em> dalla schermata iniziale.</div>
        <div class="step"><strong>4. Inserisci password</strong>Quando richiesta, digita la password <code>{html.escape(password or '')}</code> e conferma.</div>
      </div>
    </section>
    <section class="grid">
      {''.join(cards_html)}
    </section>
  </main>
  <footer>
    Ultimo aggiornamento: {datetime.now().strftime('%d/%m/%Y %H:%M')}
  </footer>
  <script>
    function selectVer(projIdx, verIdx) {{
      const card = document.getElementById('proj-' + projIdx);
      card.querySelectorAll('.v-tab').forEach((btn, i) => btn.classList.toggle('active', i === verIdx));
      card.querySelectorAll('.v-panel').forEach((pan, i) => pan.classList.toggle('active', i === verIdx));
    }}
    function copyPwd(btn) {{
      const pwd = document.getElementById('ets-pwd').textContent;
      navigator.clipboard.writeText(pwd);
      btn.textContent = 'Copiata!';
      setTimeout(() => btn.textContent = 'Copia', 1800);
    }}
  </script>
</body>
</html>
"""
    (root_dir / "index.html").write_text(page, encoding="utf-8")


def git_sync(root_dir: Path) -> None:
    try:
        subprocess.run(["git", "add", "README.md", "index.html", "projects", ".gitignore", "ets_archive.py", "aggiorna_archivio.bat"], cwd=root_dir, check=False)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=root_dir, capture_output=True, text=True, check=True)
        if not status.stdout.strip():
            print("Nessuna modifica da caricare su GitHub.")
            return
        msg = f"Aggiornamento archivio ETS ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
        subprocess.run(["git", "commit", "-m", msg], cwd=root_dir, check=True)
        subprocess.run(["git", "push"], cwd=root_dir, check=True)
        print("Push su GitHub completato con successo!")
    except subprocess.CalledProcessError as e:
        print(f"Errore Git: {e}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Archivia progetti ETS e genera documentazione per GitHub.")
    parser.add_argument("--source", default=".", help="Cartella contenente i file .knxproj (default: cartella corrente)")
    parser.add_argument("--password", default=os.environ.get("ETS_PASSWORD", "0000"), help="Password dei progetti ETS (default: 0000)")
    parser.add_argument("--push", action="store_true", help="Esegue git add, commit e push al termine")
    args = parser.parse_args()

    root_dir = Path(args.source).resolve()
    projects_dir = root_dir / "projects"
    projects_dir.mkdir(exist_ok=True)

    knx_files = sorted(root_dir.glob("*.knxproj")) + sorted(projects_dir.glob("*/*.knxproj"))
    if not knx_files:
        print(f"Nessun file .knxproj trovato in {root_dir} o {projects_dir}")
        return

    grouped: dict[str, list[dict]] = {}
    for f in knx_files:
        proj_key, version = parse_project_name_and_version(f.name)
        mtime = datetime.fromtimestamp(f.stat().st_mtime).strftime("%d/%m/%Y %H:%M")
        grouped.setdefault(proj_key, []).append({
            "path": f,
            "filename": f.name,
            "version": version,
            "mtime": mtime,
        })

    projects_summary = []
    for proj_key, versions in grouped.items():
        proj_dir = projects_dir / proj_key
        images_dir = proj_dir / "images"
        proj_dir.mkdir(parents=True, exist_ok=True)
        images_dir.mkdir(exist_ok=True)

        for v in versions:
            dest = proj_dir / v["filename"]
            if v["path"].resolve() != dest.resolve():
                shutil.move(str(v["path"]), str(dest))
            v["data"] = extract_project_data(dest, images_dir, password=args.password)

        latest = max(versions, key=lambda x: version_sort_key(x["version"]))
        latest_data = latest["data"]
        summary = generate_project_readme(proj_dir, proj_key, versions, latest_data, latest["filename"])

        cover_rel = find_existing_image(images_dir) or latest_data.get("cover_image")
        cover_url = f"projects/{proj_key}/{cover_rel}" if cover_rel else None

        unique_models = list(dict.fromkeys(d["model"] for d in latest_data["devices"] if d["model"] and d["model"] != "-"))
        projects_summary.append({
            "name": proj_key,
            "latest_version": latest["version"],
            "latest_filename": latest["filename"],
            "device_count": len(latest_data["devices"]),
            "summary": summary,
            "models": unique_models,
            "devices": latest_data["devices"],
            "versions": versions,
            "cover_url": cover_url,
        })
        print(f"[OK] {proj_key} ({latest['version']}): {len(latest_data['devices'])} componenti estratti.")

    generate_root_readme(root_dir, projects_summary)
    generate_github_pages_html(root_dir, projects_summary, args.password)
    print(f"[OK] Generato {root_dir / 'README.md'} e {root_dir / 'index.html'}")

    if args.push:
        git_sync(root_dir)


if __name__ == "__main__":
    main()
