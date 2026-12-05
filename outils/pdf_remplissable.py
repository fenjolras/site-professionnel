"""Produit un PDF remplissable à partir d'une page HTML imprimable (A4).

Le PDF est imprimé par Chrome sans en-tête ni pied de page, puis chaque zone
de réponse de la page reçoit un champ de formulaire à sa position exacte.
Le résultat se remplit avec n'importe quel lecteur gratuit : Acrobat Reader,
Edge, Chrome, Firefox, Aperçu.

Zones reconnues :
  .field .line  champ sur une ligne (le libellé est le texte du .field)
  .q .ans       champ sur plusieurs lignes (nommé d'après le numéro .num)

Usage :
  python pdf_remplissable.py <page.html> <sortie.pdf> [<copie.pdf> ...]

Dépendance : pypdf (pip install pypdf), et Google Chrome ou Microsoft Edge.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

NAVIGATEURS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
TAILLE_POLICE = 9  # en points, pour le texte saisi
PX_EN_PT = 0.75  # 1 px CSS = 0,75 pt

# Script injecté : relève la position de chaque zone, relativement à sa page.
MESURE = """
<script>
document.fonts.ready.then(() => {
  const pages = [...document.querySelectorAll('.page')];
  const zones = [];
  document.querySelectorAll('.field .line, .q .ans').forEach(el => {
    const page = el.closest('.page');
    const p = page.getBoundingClientRect(), r = el.getBoundingClientRect();
    const multi = el.classList.contains('ans');
    let nom, libelle;
    if (multi) {
      const q = el.closest('.q');
      const num = q.querySelector('.num').textContent.replace(/\\D/g, '');
      nom = 'q' + num;
      libelle = 'Question ' + num + ' : ' + q.querySelector('.txt').textContent.trim();
    } else {
      libelle = el.parentElement.firstChild.textContent.trim();
      nom = libelle;
    }
    zones.push({page: pages.indexOf(page), nom, libelle, multi,
                // intérieur de la zone, bordure exclue
                x: r.left - p.left + el.clientLeft, y: r.top - p.top + el.clientTop,
                l: el.clientWidth, h: el.clientHeight});
  });
  const out = document.createElement('pre');
  out.id = '__zones';
  out.textContent = JSON.stringify(zones);
  document.body.appendChild(out);
});
</script>
"""


def navigateur():
    for chemin in NAVIGATEURS:
        if os.path.exists(chemin):
            return chemin
    sys.exit("Chrome ou Edge introuvable.")


def lancer(nav, *args):
    base = [nav, "--headless=new", "--disable-gpu", "--hide-scrollbars",
            "--window-size=794,1123", "--virtual-time-budget=8000"]
    return subprocess.run(base + list(args), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


def mesurer(nav, html, dossier_tmp):
    """Copie la page avec le script de mesure (et une balise <base> pour garder
    les chemins relatifs des polices), puis lit le résultat dans le DOM."""
    source = html.read_text(encoding="utf-8")
    base = f'<base href="{html.parent.as_uri()}/">'
    source = source.replace("<head>", "<head>\n" + base, 1)
    source = source.replace("</body>", MESURE + "</body>", 1)
    copie = dossier_tmp / "mesure.html"
    copie.write_text(source, encoding="utf-8")
    dom = lancer(nav, "--dump-dom", copie.as_uri()).stdout
    m = re.search(r'<pre id="__zones">(.*?)</pre>', dom, re.S)
    if not m:
        sys.exit("Mesure des zones impossible : la page n'a pas renvoyé de résultat.")
    texte = m.group(1).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return json.loads(texte)


def imprimer(nav, html, pdf):
    lancer(nav, "--no-pdf-header-footer", f"--print-to-pdf={pdf}", html.as_uri())
    if not pdf.exists():
        sys.exit("Impression du PDF impossible.")


def ajouter_champs(pdf_entree, zones, pdf_sortie):
    writer = PdfWriter(clone_from=PdfReader(pdf_entree))
    police = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
        NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
    }))
    champs = ArrayObject()
    for z in zones:
        page = writer.pages[z["page"]]
        hauteur_page = float(page.mediabox.height)
        x1 = z["x"] * PX_EN_PT
        y2 = hauteur_page - z["y"] * PX_EN_PT
        x2 = x1 + z["l"] * PX_EN_PT
        y1 = y2 - z["h"] * PX_EN_PT
        champ = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Widget"),
            NameObject("/FT"): NameObject("/Tx"),
            NameObject("/T"): TextStringObject(z["nom"]),
            NameObject("/TU"): TextStringObject(z["libelle"]),
            NameObject("/Rect"): ArrayObject([FloatObject(round(v, 2)) for v in (x1, y1, x2, y2)]),
            NameObject("/F"): NumberObject(4),  # imprimable
            NameObject("/Ff"): NumberObject(4096 if z["multi"] else 0),  # 4096 : plusieurs lignes
            NameObject("/DA"): TextStringObject(f"/Helv {TAILLE_POLICE} Tf 0 g"),
            NameObject("/MK"): DictionaryObject(),  # ni bordure ni fond : le cadre dessiné par la page reste visible
            NameObject("/P"): page.indirect_reference,
        })
        ref = writer._add_object(champ)
        if "/Annots" not in page:
            page[NameObject("/Annots")] = ArrayObject()
        page["/Annots"].append(ref)
        champs.append(ref)
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject({
        NameObject("/Fields"): champs,
        NameObject("/NeedAppearances"): BooleanObject(True),
        NameObject("/DA"): TextStringObject(f"/Helv {TAILLE_POLICE} Tf 0 g"),
        NameObject("/DR"): DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/Helv"): police}),
        }),
    })
    with open(pdf_sortie, "wb") as f:
        writer.write(f)


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    html = Path(sys.argv[1]).resolve()
    sorties = [Path(p).resolve() for p in sys.argv[2:]]
    nav = navigateur()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        zones = mesurer(nav, html, tmp)
        brut = tmp / "brut.pdf"
        imprimer(nav, html, brut)
        ajouter_champs(brut, zones, sorties[0])
    for copie in sorties[1:]:
        shutil.copyfile(sorties[0], copie)
    print(f"{len(zones)} champs ajoutés : " + ", ".join(z["nom"] for z in zones))
    for s in sorties:
        print("  ->", s)


if __name__ == "__main__":
    main()
