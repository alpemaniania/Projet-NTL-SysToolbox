"""Menu interactif : choisit une fonction et demande ses arguments."""

import getpass

from . import __version__
from .cli import executer
from .config import ErreurConfig
from .registre import FONCTIONS
from .resultat import NOMS, OK


def _demander(question, defaut=""):
    saisie = input(f"  {question}" + (f" [{defaut}]" if defaut else "") + " : ").strip()
    return saisie or defaut


def _arguments(fonction, conf):
    valeurs = {}
    for a in fonction.arguments:
        defaut = a.defaut(conf) if a.defaut else ""
        valeurs[a.cle] = _demander(a.question, defaut) or None
    for nom in fonction.secrets:
        # Saisie masquée, gardée en mémoire le temps de la session seulement.
        if not conf["secrets"].get(nom):
            conf["secrets"][nom] = getpass.getpass(f"  Mot de passe {nom} (Entrée pour ignorer) : ")
    return valeurs


def _choisir(titre, options, sortie="Retour"):
    print(f"\n=== {titre} ===")
    for i, (libelle, _) in enumerate(options, 1):
        print(f"  {i}. {libelle}")
    print(f"  0. {sortie}")
    while True:
        choix = input("Choix : ").strip()
        if choix == "0":
            return None
        if choix.isdigit() and 1 <= int(choix) <= len(options):
            return options[int(choix) - 1][1]
        print("Choix invalide.")


def menu(conf):
    print(f"NTL-SysToolbox {__version__}")
    modules = list(dict.fromkeys((f.titre_module, f.module) for f in FONCTIONS))
    dernier = OK
    try:
        while True:
            module = _choisir("Menu principal", modules, "Quitter")
            if module is None:
                return dernier
            while True:
                f = _choisir(next(t for t, m in modules if m == module),
                             [(f.titre, f) for f in FONCTIONS if f.module == module])
                if f is None:
                    break
                try:
                    valeurs = _arguments(f, conf)
                except ErreurConfig as e:
                    print(f"Erreur : {e}")
                    continue
                dernier = executer(f, conf, valeurs)
                print(f"  code retour : {dernier} ({NOMS[dernier]})")
    except (EOFError, KeyboardInterrupt):
        print("\nAu revoir.")
        return dernier
