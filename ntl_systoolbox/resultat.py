"""Résultat commun à toutes les fonctions : texte, JSON horodaté et code retour."""

import json
import os
import time
from datetime import datetime

from . import __version__

OK, AVERTISSEMENT, CRITIQUE, INCONNU = 0, 1, 2, 3
NOMS = {OK: "OK", AVERTISSEMENT: "AVERTISSEMENT", CRITIQUE: "CRITIQUE", INCONNU: "INCONNU"}
# Du moins grave au plus grave : un CRITIQUE l'emporte sur un INCONNU.
GRAVITE = [OK, AVERTISSEMENT, INCONNU, CRITIQUE]


def pire(codes):
    """Code le plus grave d'une liste (OK si elle est vide)."""
    return max(codes, key=GRAVITE.index, default=OK)


def seuil(valeur, avertissement, critique):
    """Compare un pourcentage à deux seuils."""
    if valeur >= critique:
        return CRITIQUE
    return AVERTISSEMENT if valeur >= avertissement else OK


class Resultat:
    """Une exécution : une liste de contrôles, des données et des fichiers produits."""

    def __init__(self, fonction, cible=""):
        self.fonction = fonction
        self.cible = cible
        self.controles = []
        self.donnees = {}
        self.fichiers = []
        self.debut = datetime.now().astimezone()
        self._t0 = time.monotonic()

    def ajouter(self, nom, code, message, valeur=None):
        self.controles.append({"nom": nom, "code": code, "statut": NOMS[code],
                               "message": message, "valeur": valeur})
        return code

    @property
    def code(self):
        # Aucun contrôle effectué : on ne peut pas annoncer que tout va bien.
        return pire(c["code"] for c in self.controles) if self.controles else INCONNU

    def en_dict(self):
        return {
            "outil": "NTL-SysToolbox", "version": __version__,
            "fonction": self.fonction, "cible": self.cible,
            "horodatage": self.debut.isoformat(timespec="seconds"),
            "duree_s": round(time.monotonic() - self._t0, 3),
            "code_retour": self.code, "statut": NOMS[self.code],
            "controles": self.controles, "donnees": self.donnees,
            "fichiers": [str(f) for f in self.fichiers],
        }

    def texte(self):
        lignes = [f"[{NOMS[self.code]}] {self.fonction} {self.cible}".rstrip()
                  + f"  ({self.debut:%d/%m/%Y %H:%M:%S})"]
        lignes += [f"  {NOMS[c['code']]:<14}{c['nom']} : {c['message']}" for c in self.controles]
        lignes += [f"  fichier : {f}" for f in self.fichiers]
        return "\n".join(lignes)

    def enregistrer(self, dossier):
        """Écrit le JSON horodaté et renvoie son chemin."""
        os.makedirs(dossier, exist_ok=True)
        base = f"{self.debut:%Y-%m-%d_%H%M%S}_{self.fonction.replace(' ', '-')}"
        contenu = json.dumps(self.en_dict(), ensure_ascii=False, indent=2, default=str)
        n = 0
        while True:
            chemin = os.path.join(dossier, base + (f"_{n}" if n else "") + ".json")
            try:
                # "x" : n'écrase jamais le résultat d'une autre exécution.
                with open(chemin, "x", encoding="utf-8") as f:
                    f.write(contenu + "\n")
                return chemin
            except FileExistsError:
                n += 1
