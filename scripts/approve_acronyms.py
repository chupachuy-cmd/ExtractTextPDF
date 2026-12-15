"""Aprueba un primer lote de siglas verificadas.

No escanea PDFs: actualiza ``acronyms/global.json`` con una lista editorial
revisada y regenera ``candidates.csv`` y el informe de aprobadas.
"""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "acronyms" / "global.json"
CSV = ROOT / "acronyms" / "candidates.csv"
REPORT = ROOT / "INFORME_SIGLAS_APROBADAS.md"
TODAY = date.today().isoformat()

# (expansión, idioma, categoría, tipo, fuente, url)
APPROVALS: dict[str, tuple[str, str, str, str, str, str]] = {
    # Instituciones mexicanas
    "UNAM": ("Universidad Nacional Autónoma de México", "es", "institución", "sigla", "official", "https://www.unam.mx/"),
    "SEP": ("Secretaría de Educación Pública", "es", "institución", "sigla", "official", "https://www.gob.mx/sep"),
    "INEGI": ("Instituto Nacional de Estadística y Geografía", "es", "institución", "sigla", "official", "https://www.inegi.org.mx/"),
    "DOF": ("Diario Oficial de la Federación", "es", "institución", "sigla", "official", "https://www.dof.gob.mx/"),
    "NEM": ("Nueva Escuela Mexicana", "es", "educación", "sigla", "official", "https://www.gob.mx/sep"),
    "TDAH": ("Trastorno por Déficit de Atención con Hiperactividad", "es", "salud", "sigla", "official", "https://www.gob.mx/salud"),
    "IPN": ("Instituto Politécnico Nacional", "es", "institución", "sigla", "official", "https://www.ipn.mx/"),
    "CEPAL": ("Comisión Económica para América Latina y el Caribe", "es", "institución", "sigla", "official", "https://www.cepal.org/es"),
    "ANUIES": ("Asociación Nacional de Universidades e Instituciones de Educación Superior", "es", "institución", "sigla", "official", "https://www.anuies.mx/"),
    "UAM": ("Universidad Autónoma Metropolitana", "es", "institución", "sigla", "official", "https://www.uam.mx/"),
    "UAQ": ("Universidad Autónoma de Querétaro", "es", "institución", "sigla", "official", "https://www.uaq.mx/"),
    "UANL": ("Universidad Autónoma de Nuevo León", "es", "institución", "sigla", "official", "https://www.uanl.mx/"),
    "BUAP": ("Benemérita Universidad Autónoma de Puebla", "es", "institución", "sigla", "official", "https://www.buap.mx/"),
    "UV": ("Universidad Veracruzana", "es", "institución", "sigla", "official", "https://www.uv.mx/"),
    "ITESO": ("Instituto Tecnológico y de Estudios Superiores de Occidente", "es", "institución", "sigla", "official", "https://iteso.mx/"),
    "UACH": ("Universidad Autónoma Chapingo", "es", "institución", "sigla", "official", "https://www.chapingo.mx/"),
    "UNRC": ("Universidad Nacional Rosario Castellanos", "es", "institución", "sigla", "official", "https://universidadnacionalrosariocastellanos.mx/"),
    "SECIHTI": ("Secretaría de Ciencia, Humanidades, Tecnología e Innovación", "es", "institución", "sigla", "official", "https://secihti.mx/"),
    "SNII": ("Sistema Nacional de Investigadoras e Investigadores", "es", "institución", "sigla", "official", "https://secihti.mx/snii/"),
    "PRODEP": ("Programa para el Desarrollo Profesional Docente", "es", "educación", "sigla", "official", "https://www.gob.mx/sep"),
    "SEMARNAT": ("Secretaría de Medio Ambiente y Recursos Naturales", "es", "institución", "sigla", "official", "https://www.gob.mx/semarnat"),
    "PROFEPA": ("Procuraduría Federal de Protección al Ambiente", "es", "institución", "sigla", "official", "https://www.gob.mx/profepa"),
    "FCE": ("Fondo de Cultura Económica", "es", "institución", "sigla", "official", "https://www.fce.com.mx/"),
    "CDMX": ("Ciudad de México", "es", "geografía", "sigla", "official", "https://www.cdmx.gob.mx/"),
    "IES": ("Instituciones de Educación Superior", "es", "educación", "sigla", "manual", ""),
    "MIPYMES": ("Micro, Pequeñas y Medianas Empresas", "es", "economía", "sigla", "manual", ""),
    "ECA": ("Escuela de Ciencias Agrarias", "es", "institución", "sigla", "manual", ""),
    "HAU": ("Huerto Agroecológico Universitario", "es", "proyecto", "sigla", "manual", ""),
    "HENO": ("Huerto Etnoecológico de Narrativas y Observación", "es", "proyecto", "sigla", "manual", ""),
    "MIPCE": ("Maestría en Interculturalidad para la Paz y los Conflictos Escolares", "es", "educación", "sigla", "manual", ""),
    "MATSA": ("Maestría en Agroecología, Territorio y Soberanía Alimentaria", "es", "educación", "sigla", "manual", ""),
    "CAM": ("Centro de Atención Múltiple", "es", "educación", "sigla", "manual", ""),
    "USAER": ("Unidad de Servicio de Apoyo a la Educación Regular", "es", "educación", "sigla", "manual", ""),
    "ENPEM": ("Escuelas Normales Públicas del Estado de México", "es", "educación", "sigla", "manual", ""),
    "ENT": ("Escuela Normal de Tecámac", "es", "institución", "sigla", "manual", ""),
    "LEP": ("Licenciatura en Educación Primaria", "es", "educación", "sigla", "manual", ""),
    "SGC": ("Sistema de Gestión de la Calidad", "es", "gestión", "sigla", "manual", ""),
    "AMLO": ("Andrés Manuel López Obrador", "es", "persona", "sigla", "manual", ""),
    # Organismos internacionales
    "ONU": ("Organización de las Naciones Unidas", "es", "organismo", "sigla", "official", "https://www.un.org/es/"),
    "FAO": ("Food and Agriculture Organization of the United Nations", "en", "organismo", "sigla", "official", "https://www.fao.org/"),
    "OMS": ("Organización Mundial de la Salud", "es", "organismo", "sigla", "official", "https://www.who.int/es"),
    "UNESCO": ("Organización de las Naciones Unidas para la Educación, la Ciencia y la Cultura", "es", "organismo", "sigla", "official", "https://www.unesco.org/es"),
    "ISO": ("Organización Internacional de Normalización", "es", "organismo", "sigla", "official", "https://www.iso.org/"),
    "OCDE": ("Organización para la Cooperación y el Desarrollo Económicos", "es", "organismo", "sigla", "official", "https://www.oecd.org/"),
    "OECD": ("Organisation for Economic Co-operation and Development", "en", "organismo", "sigla", "official", "https://www.oecd.org/"),
    "ODS": ("Objetivos de Desarrollo Sostenible", "es", "política", "sigla", "official", "https://www.un.org/sustainabledevelopment/es/"),
    "PIB": ("Producto Interno Bruto", "es", "economía", "sigla", "manual", ""),
    # Salud y psicología
    "COVID-19": ("enfermedad por coronavirus 2019", "es", "salud", "sigla", "official", "https://www.who.int/es/emergencies/diseases/novel-coronavirus-2019"),
    "SARS": ("síndrome respiratorio agudo grave", "es", "salud", "sigla", "official", "https://www.who.int/es/health-topics/severe-acute-respiratory-syndrome"),
    "TEA": ("Trastorno del Espectro Autista", "es", "salud", "sigla", "manual", ""),
    "ADHD": ("Attention-Deficit/Hyperactivity Disorder", "en", "salud", "sigla", "manual", ""),
    "ASD": ("Autism Spectrum Disorder", "en", "salud", "sigla", "manual", ""),
    "TDA-A": ("Trastorno por Déficit de Atención en Adultos", "es", "salud", "sigla", "manual", ""),
    "DSM": ("Diagnostic and Statistical Manual of Mental Disorders", "en", "salud", "sigla", "official", "https://www.psychiatry.org/psychiatrists/practice/dsm"),
    "DSM-5": ("Diagnostic and Statistical Manual of Mental Disorders, Fifth Edition", "en", "salud", "sigla", "official", "https://www.psychiatry.org/psychiatrists/practice/dsm"),
    # Tecnología y estadística
    "IA": ("Inteligencia Artificial", "es", "tecnología", "sigla", "manual", ""),
    "IAG": ("Inteligencia Artificial Generativa", "es", "tecnología", "sigla", "manual", ""),
    "AI": ("Artificial Intelligence", "en", "tecnología", "sigla", "manual", ""),
    "TIC": ("Tecnologías de la Información y la Comunicación", "es", "tecnología", "sigla", "manual", ""),
    "SPSS": ("Statistical Package for the Social Sciences", "en", "software", "sigla", "official", "https://www.ibm.com/spss"),
    "IEEE": ("Institute of Electrical and Electronics Engineers", "en", "organismo", "sigla", "official", "https://www.ieee.org/"),
    "VHDL": ("VHSIC Hardware Description Language", "en", "tecnología", "sigla", "manual", ""),
    "PWM": ("modulación por ancho de pulso", "es", "electrónica", "sigla", "manual", ""),
    "RF": ("radiofrecuencia", "es", "electrónica", "sigla", "manual", ""),
    "SC": ("Suma de Cuadrados", "es", "estadística", "sigla", "manual", ""),
    "FF": ("flip-flop", "es", "electrónica", "sigla", "manual", ""),
    "FFT": ("Fast Fourier Transform", "en", "matemáticas", "sigla", "manual", ""),
    "IIR": ("Infinite Impulse Response", "en", "electrónica", "sigla", "manual", ""),
    "FIR": ("Finite Impulse Response", "en", "electrónica", "sigla", "manual", ""),
    "SPI": ("Serial Peripheral Interface", "en", "electrónica", "sigla", "manual", ""),
    "I2C": ("Inter-Integrated Circuit", "en", "electrónica", "sigla", "manual", ""),
    "UART": ("Universal Asynchronous Receiver-Transmitter", "en", "electrónica", "sigla", "manual", ""),
    "SNR": ("Signal-to-Noise Ratio", "en", "electrónica", "sigla", "manual", ""),
    "BCD": ("Binary-Coded Decimal", "en", "electrónica", "sigla", "manual", ""),
    "RAM": ("Random-Access Memory", "en", "tecnología", "sigla", "manual", ""),
    "ROM": ("Read-Only Memory", "en", "tecnología", "sigla", "manual", ""),
    "RTL": ("Register-Transfer Level", "en", "electrónica", "sigla", "manual", ""),
    "FSM": ("Finite State Machine", "en", "electrónica", "sigla", "manual", ""),
    "CORDIC": ("COordinate Rotation DIgital Computer", "en", "matemáticas", "sigla", "manual", ""),
    "ADS": ("Advanced Design System", "en", "software", "sigla", "manual", ""),
    "VNA": ("Vector Network Analyzer", "en", "electrónica", "sigla", "manual", ""),
    # Abreviaturas societarias
    "S.A": ("Sociedad Anónima", "es", "derecho", "abreviatura", "manual", ""),
    "C.V": ("Capital Variable", "es", "derecho", "abreviatura", "manual", ""),
}


def main() -> int:
    payload = json.loads(DB.read_text(encoding="utf-8"))
    entries = payload["entries"]
    added = 0
    updated = 0
    for acronym, (expansion, language, category, kind, source, url) in APPROVALS.items():
        entry = entries.get(acronym)
        if entry is None:
            entry = {
                "expansion": "",
                "type": kind,
                "language": language,
                "category": category,
                "scope": "global",
                "status": "candidate",
                "source": source,
                "source_url": url,
                "occurrences": 0,
                "books": [],
                "book_count": 0,
                "first_page": None,
                "confidence": 0.0,
                "examples": [],
                "notes": "",
            }
            entries[acronym] = entry
            added += 1
        else:
            updated += 1
        entry.update(
            {
                "expansion": expansion,
                "type": kind,
                "language": language,
                "category": category,
                "scope": "global",
                "status": "approved",
                "source": source,
                "source_url": url,
                "reviewed_by": "revisión inicial",
                "reviewed_at": TODAY,
                "confidence": 1.0,
                "glossary": True,
                "notes": "Aprobación inicial; verificar contra fuente oficial si se edita.",
            }
        )
    payload["approved"] = len(APPROVALS)
    payload["reviewed_at"] = TODAY
    for acronym, note in {
        "IC": "Ambigua: Ingeniería Civil / intervalo de confianza. No aprobar globalmente.",
    }.items():
        entry = entries.get(acronym)
        if entry is not None:
            entry["status"] = "ambiguous"
            entry["notes"] = note
            entry.pop("reviewed_by", None)
            entry.pop("reviewed_at", None)
            entry["confidence"] = 0.5
    DB.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    rows = sorted(entries.items(), key=lambda item: (-item[1]["occurrences"], item[0]))
    with CSV.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "sigla",
                "estado",
                "expansion",
                "confianza",
                "ocurrencias",
                "obras",
                "primera_pagina",
                "ejemplo",
                "revisado_por",
            ]
        )
        for acronym, entry in rows:
            writer.writerow(
                [
                    acronym,
                    entry["status"],
                    entry["expansion"],
                    entry["confidence"],
                    entry["occurrences"],
                    entry["book_count"],
                    entry["first_page"],
                    (entry["examples"][0] if entry["examples"] else "")[:180],
                    entry.get("reviewed_by", ""),
                ]
            )

    approved = sorted(
        ((acronym, entry) for acronym, entry in entries.items() if entry["status"] == "approved"),
        key=lambda item: item[0],
    )
    lines = [
        "# Informe · siglas aprobadas (primer lote)",
        "",
        f"**Fecha:** {TODAY}",
        f"**Aprobadas:** {len(approved)}",
        f"**Entradas totales:** {len(entries)}",
        f"**Nuevas en la base:** {added} · **Actualizadas:** {updated}",
        "",
        "Aprobación inicial de siglas institucionales, organismos, salud y",
        "tecnología. Las expansiones están contrastadas con la fuente indicada",
        "cuando existe; las de fuente `manual` requieren revisión editorial final.",
        "",
        "| Sigla | Expansión | Categoría | Fuente |",
        "|---|---|---|---|",
    ]
    for acronym, entry in approved:
        lines.append(
            "| `%s` | %s | %s | %s |"
            % (
                acronym,
                entry["expansion"],
                entry["category"],
                entry["source_url"] or entry["source"],
            )
        )
    lines.extend(
        [
            "",
            "## Pendiente",
            "",
            "- Revisar las `proposed` y `ambiguous` restantes.",
            "- Confirmar las entradas de fuente `manual` una por una.",
            "- Promocionar a `domains/` o `global.json` las que se repitan.",
            "- No publicar `<abbr>` sin que la entrada esté `approved`.",
            "",
        ]
    )
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Aprobadas: {len(approved)}; nuevas: {added}; actualizadas: {updated}")
    print(f"Base: {DB}")
    print(f"Informe: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
