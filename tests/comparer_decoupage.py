#!/usr/bin/env python3
"""Le découpage n'a-t-il fait que DÉPLACER le code ?

Compare chaque fonction, classe et constante de karediag.py et kdiag/*.py à
celles de karediag.py avant le découpage (commentaires et mise en page mis à
part). À lancer après chaque lot : python3 tests/comparer_decoupage.py [commit]
"""

import ast
import glob
import os
import subprocess
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFERENCE = "a2f1a9b"  # dernier code de la 8.8.11 ; à avancer si elle est corrigée


def definitions(sources):
    trouvees = {}
    for source in sources:
        for noeud in ast.parse(source).body:
            noms = [noeud.name] if hasattr(noeud, "name") else [
                c.id for c in getattr(noeud, "targets", []) if isinstance(c, ast.Name)]
            for nom in noms:
                if nom in trouvees:
                    sys.exit(f"Défini deux fois : {nom}")
                trouvees[nom] = ast.dump(noeud)
    return trouvees


def main():
    reference = sys.argv[1] if len(sys.argv) > 1 else REFERENCE
    ancien = subprocess.run(["git", "-C", RACINE, "show", reference + ":karediag.py"],
                            capture_output=True, text=True)
    if ancien.returncode != 0:
        sys.exit(ancien.stderr)
    sources = []
    for chemin in [os.path.join(RACINE, "karediag.py"),
                   *glob.glob(os.path.join(RACINE, "kdiag", "**", "*.py"), recursive=True)]:
        with open(chemin, encoding="utf-8") as f:
            sources.append(f.read())
    avant, apres = definitions([ancien.stdout]), definitions(sources)
    ecarts = sorted(n for n in avant.keys() | apres.keys() if avant.get(n) != apres.get(n))
    if ecarts:
        sys.exit("Différences : " + ", ".join(ecarts))
    print(f"{len(apres)} définitions identiques à {reference}.")


if __name__ == "__main__":
    main()
