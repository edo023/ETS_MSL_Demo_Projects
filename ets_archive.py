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
    for p in sorted(projects_summary, key=lambda x: x["name"].lower()):
        name_esc = html.escape(p["name"])
        ver_esc = html.escape(p["latest_version"])
        lic = required_license(p["device_count"])
        lic_cls = "badge-demo" if p["device_count"] <= 5 else ("badge-lite" if p["device_count"] <= 20 else "badge-pro")
        desc_plain = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(p["summary"]))
        cover_html = (
            f'<img src="{html.escape(p["cover_url"])}" alt="{name_esc}" class="card-img">'
            if p.get("cover_url")
            else '<div class="card-img placeholder">KNX / ETS</div>'
        )
        dl_url = html.escape(f"projects/{p['name']}/{p['latest_filename']}")

        versions_sorted = sorted(p["versions"], key=lambda x: version_sort_key(x["version"]), reverse=True)
        version_blocks = []
        for idx, v in enumerate(versions_sorted):
            v_devs = v.get("data", {}).get("devices", [])
            v_lic = required_license(len(v_devs))
            v_url = html.escape(f"projects/{p['name']}/{v['filename']}")
            v_ver = html.escape(v["version"])
            v_rows = "".join(
                f"<tr><td><code>{html.escape(d['address'])}</code></td>"
                f"<td><code>{html.escape(d.get('order', '-'))}</code></td>"
                f"<td>{html.escape(d['model'])}</td></tr>"
                for d in v_devs
            )
            v_table = (
                "<table><thead><tr><th>Ind.</th><th>Codice</th><th>Dispositivo</th></tr></thead>"
                f"<tbody>{v_rows}</tbody></table>"
                if v_rows
                else "<p>Nessun componente estratto.</p>"
            )
            open_attr = " open" if idx == 0 else ""
            version_blocks.append(f"""
            <details{open_attr}>
              <summary>
                <span><strong>{v_ver}</strong> &bull; {len(v_devs)} disp. ({html.escape(v_lic)})</span>
                <a class="btn-mini" href="{v_url}" download onclick="event.stopPropagation()">Scarica {v_ver}</a>
              </summary>
              <div class="table-wrap">{v_table}</div>
            </details>""")

        cards_html.append(f"""
        <article class="card">
          {cover_html}
          <div class="card-body">
            <div class="card-top">
              <h2>{name_esc}</h2>
              <span class="badge {lic_cls}">{html.escape(lic)}</span>
            </div>
            <p class="meta">Versioni disponibili: <strong>{len(versions_sorted)}</strong> &bull; Ultima: <strong>{ver_esc}</strong></p>
            <p class="desc">{desc_plain}</p>
            <p class="hint">&#9888;&#65039; <strong>Scegli la versione in base ai codici dei dispositivi</strong> che hai nel quadro:</p>
            <div class="versions-list">
              {''.join(version_blocks)}
            </div>
          </div>
        </article>
        """)

    pwd_box = (
        f'<div class="pwd-box">Password per aprire i progetti in ETS: <code id="ets-pwd">{html.escape(password)}</code> '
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
      --bg: #f4f6f9;
      --card: #ffffff;
      --text: #1f2937;
      --muted: #6b7280;
      --primary: #0f766e;
      --primary-hover: #0d5e57;
      --border: #e5e7eb;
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
      padding: 2.2rem 1.2rem;
      text-align: center;
    }}
    header h1 {{ margin: 0 0 0.4rem; font-size: 1.9rem; }}
    header p {{ margin: 0; opacity: 0.92; max-width: 680px; margin-inline: auto; }}
    main {{ max-width: 1120px; margin: 1.5rem auto 3rem; padding: 0 1rem; }}
    .guide {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.2rem 1.4rem;
      margin-bottom: 1.8rem;
      box-shadow: 0 1px 3px rgba(0,0,0,0.05);
    }}
    .guide h2 {{ margin: 0 0 0.6rem; font-size: 1.15rem; }}
    .guide ol {{ margin: 0.4rem 0 0.8rem 1.2rem; padding: 0; }}
    .guide li {{ margin-bottom: 0.25rem; }}
    .pwd-box {{
      display: inline-flex;
      align-items: center;
      gap: 0.6rem;
      background: #ecfdf5;
      border: 1px solid #a7f3d0;
      padding: 0.45rem 0.8rem;
      border-radius: 8px;
      font-size: 0.95rem;
    }}
    .pwd-box code {{ font-weight: 700; font-size: 1rem; color: #065f46; }}
    .pwd-box button {{
      border: none;
      background: var(--primary);
      color: #fff;
      padding: 0.25rem 0.6rem;
      border-radius: 6px;
      cursor: pointer;
      font-size: 0.85rem;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(310px, 1fr));
      gap: 1.4rem;
    }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
      box-shadow: 0 2px 6px rgba(0,0,0,0.05);
    }}
    .card-img {{
      width: 100%;
      height: 190px;
      object-fit: cover;
      background: #e5e7eb;
    }}
    .card-img.placeholder {{
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--muted);
      font-weight: 700;
      font-size: 1.2rem;
    }}
    .card-body {{ padding: 1.2rem; display: flex; flex-direction: column; flex: 1; }}
    .card-top {{ display: flex; justify-content: space-between; align-items: center; gap: 0.5rem; }}
    .card-top h2 {{ margin: 0; font-size: 1.2rem; }}
    .badge {{
      font-size: 0.78rem;
      font-weight: 600;
      padding: 0.25rem 0.6rem;
      border-radius: 999px;
      white-space: nowrap;
    }}
    .badge-demo {{ background: #dcfce7; color: #166534; }}
    .badge-lite {{ background: #fef3c7; color: #92400e; }}
    .badge-pro {{ background: #fee2e2; color: #991b1b; }}
    .meta {{ margin: 0.4rem 0 0.7rem; font-size: 0.9rem; color: var(--muted); }}
    .desc {{ margin: 0 0 1rem; font-size: 0.95rem; }}
    .actions {{ margin-top: auto; margin-bottom: 0.9rem; }}
    .btn-download {{
      display: block;
      text-align: center;
      background: var(--primary);
      color: #fff;
      text-decoration: none;
      font-weight: 600;
      padding: 0.7rem 1rem;
      border-radius: 8px;
      transition: background 0.15s;
    }}
    .btn-download:hover {{ background: var(--primary-hover); }}
    details {{
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.5rem 0.75rem;
      background: #f9fafb;
      margin-bottom: 0.55rem;
    }}
    summary {{
      cursor: pointer;
      font-size: 0.9rem;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.5rem;
    }}
    .btn-mini {{
      background: var(--primary);
      color: #fff;
      text-decoration: none;
      font-weight: 600;
      font-size: 0.8rem;
      padding: 0.3rem 0.65rem;
      border-radius: 6px;
      white-space: nowrap;
    }}
    .btn-mini:hover {{ background: var(--primary-hover); }}
    .hint {{
      margin: 0 0 0.6rem;
      font-size: 0.86rem;
      background: #fffbeb;
      border: 1px solid #fde68a;
      color: #92400e;
      padding: 0.45rem 0.65rem;
      border-radius: 8px;
    }}
    .versions-list {{ margin-top: auto; }}
    .table-wrap {{ overflow-x: auto; margin-top: 0.6rem; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.82rem; }}
    th, td {{ text-align: left; padding: 0.35rem 0.4rem; border-bottom: 1px solid var(--border); }}
    .versions {{ margin: 0.3rem 0 0; font-size: 0.82rem; color: var(--muted); }}
    .versions a {{ color: var(--primary); text-decoration: none; }}
    .versions a:hover {{ text-decoration: underline; }}
    footer {{ text-align: center; color: var(--muted); font-size: 0.85rem; padding: 1rem; }}
  </style>
</head>
<body>
  <header>
    <h1>Progetti ETS (KNX) &mdash; Area Clienti</h1>
    <p>Scegli il tuo impianto, controlla i componenti e scarica il file pronto da importare in ETS con un clic.</p>
  </header>
  <main>
    <section class="guide">
      <h2>Come scaricare e aprire un progetto in ETS (4 passaggi)</h2>
      <ol>
        <li>Clicca sul pulsante verde <strong>Scarica Progetto</strong> qui sotto per salvare il file <code>.knxproj</code> sul tuo computer.</li>
        <li>Apri <strong>ETS</strong> e clicca su <strong>Importa Progetto</strong> nella schermata iniziale.</li>
        <li>Seleziona il file <code>.knxproj</code> appena scaricato.</li>
        <li>Quando richiesto, inserisci la password del progetto e conferma.</li>
      </ol>
      {pwd_box}
    </section>
    <section class="grid">
      {''.join(cards_html)}
    </section>
  </main>
  <footer>
    Ultimo aggiornamento: {datetime.now().strftime('%d/%m/%Y %H:%M')}
  </footer>
  <script>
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
