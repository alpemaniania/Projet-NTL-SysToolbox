"""Configuration : valeurs par défaut < fichier TOML < variables d'environnement."""

import copy
import os
import tomllib

DEFAUTS = {
    "ad": {"controleurs": [], "domaine": "", "nom_dns_test": ""},
    "winrm": {"utilisateur": "", "port": 5985, "tls": False},
    "ssh": {"serveurs": [], "utilisateur": "", "cle": "", "port": 22, "accepter_nouvelles_cles": False},
    "mysql": {"hote": "", "port": 3306, "base": "wms", "utilisateur": "", "tls": True, "ca": ""},
    "sorties": {"dossier": "sorties", "sauvegardes": "sauvegardes", "rapports": "rapports"},
    "seuils": {"cpu": [80, 95], "ram": [85, 95], "disque": [80, 90], "mysql_connexions": [70, 90]},
    "audit": {"bientot_jours": 180, "cibles": [], "nmap": "nmap", "max_adresses": 1024},
    "sauvegarde": {"etat": "etat", "alerte_min": [90, 180], "alerte_restauration_j": [8, 15], "garder_heures": 48,
                   "garder_jours": 7, "garder_semaines": 4, "garder_mois": 6, "chute_lignes_pct": 50,
                   "image": "mysql:8.4"},
    "reseau": {"delai_s": 8},
}

# Variable d'environnement -> (section, clé)
ENV = {
    "NTL_DC_HOSTS": ("ad", "controleurs"),
    "NTL_AD_DOMAINE": ("ad", "domaine"),
    "NTL_DNS_TEST_NAME": ("ad", "nom_dns_test"),
    "NTL_WINRM_USER": ("winrm", "utilisateur"),
    "NTL_LINUX_HOSTS": ("ssh", "serveurs"),
    "NTL_SSH_USER": ("ssh", "utilisateur"),
    "NTL_SSH_KEY": ("ssh", "cle"),
    "NTL_MYSQL_HOST": ("mysql", "hote"),
    "NTL_MYSQL_PORT": ("mysql", "port"),
    "NTL_MYSQL_DB": ("mysql", "base"),
    "NTL_MYSQL_USER": ("mysql", "utilisateur"),
    "NTL_SORTIES": ("sorties", "dossier"),
    "NTL_SAUVEGARDES": ("sorties", "sauvegardes"),
    "NTL_RAPPORTS": ("sorties", "rapports"),
    "NTL_ETAT": ("sauvegarde", "etat"),
    "NTL_AUDIT_CIBLES": ("audit", "cibles"),
}
# Les secrets ne sont lus QUE dans l'environnement, jamais dans le fichier.
SECRETS = {"mysql": "NTL_MYSQL_PASSWORD", "winrm": "NTL_WINRM_PASSWORD"}


class ErreurConfig(Exception):
    """Configuration absente ou invalide."""


def _convertir(texte, modele):
    if isinstance(modele, bool):
        return texte.strip().lower() in ("1", "true", "oui", "yes")
    if isinstance(modele, int):
        return int(texte)
    if isinstance(modele, list):
        return [v.strip() for v in texte.split(",") if v.strip()]
    return texte


def charger(chemin=None, environ=None):
    """Renvoie la configuration complète."""
    environ = os.environ if environ is None else environ
    conf = copy.deepcopy(DEFAUTS)
    chemin = chemin or environ.get("NTL_CONFIG") or ("config.toml" if os.path.exists("config.toml") else None)
    if chemin:
        try:
            with open(chemin, "rb") as f:
                lu = tomllib.load(f)
        except OSError as e:
            raise ErreurConfig(f"fichier de configuration illisible : {e}") from e
        except tomllib.TOMLDecodeError as e:
            raise ErreurConfig(f"fichier de configuration invalide : {e}") from e
        for section, valeurs in lu.items():
            if section not in conf or not isinstance(valeurs, dict):
                raise ErreurConfig(f"section inconnue : [{section}]")
            for cle, valeur in valeurs.items():
                if cle not in conf[section]:
                    raise ErreurConfig(f"clé inconnue : {section}.{cle}")
                if type(valeur) is not type(DEFAUTS[section][cle]):
                    raise ErreurConfig(f"type incorrect : {section}.{cle}")
                conf[section][cle] = valeur
    for nom, (section, cle) in ENV.items():
        if environ.get(nom):
            try:
                conf[section][cle] = _convertir(environ[nom], DEFAUTS[section][cle])
            except ValueError as e:
                raise ErreurConfig(f"variable {nom} invalide") from e
    paires = {f"seuils.{c}": v for c, v in conf["seuils"].items()}
    paires.update({f"sauvegarde.{c}": conf["sauvegarde"][c] for c in ("alerte_min", "alerte_restauration_j")})
    for cle, valeur in paires.items():
        if len(valeur) != 2 or not all(isinstance(v, (int, float)) for v in valeur) or valeur[0] > valeur[1]:
            raise ErreurConfig(f"{cle} : deux nombres attendus, [avertissement, critique]")
    for cle in ("garder_heures", "garder_jours", "garder_semaines", "garder_mois"):
        if conf["sauvegarde"][cle] < 1:
            raise ErreurConfig(f"sauvegarde.{cle} : 1 au minimum")
    conf["secrets"] = {nom: environ.get(var, "") for nom, var in SECRETS.items()}
    return conf


def exiger(conf, section, cle):
    """Valeur obligatoire, avec un message clair si elle manque."""
    valeur = conf[section][cle]
    if not valeur:
        var = next((n for n, v in ENV.items() if v == (section, cle)), None)
        raise ErreurConfig(f"{section}.{cle} n'est pas renseigné" + (f" (variable {var})" if var else ""))
    return valeur


def secret(conf, nom):
    """Mot de passe lu dans l'environnement."""
    if not conf["secrets"].get(nom):
        raise ErreurConfig(f"mot de passe absent : variable {SECRETS[nom]}")
    return conf["secrets"][nom]
