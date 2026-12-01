"""Tests sans réseau :  python -m unittest"""

import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from ntl_systoolbox import audit, cli, config, diagnostic, planification, sauvegarde
from ntl_systoolbox.registre import FONCTIONS
from ntl_systoolbox.resultat import AVERTISSEMENT, CRITIQUE, INCONNU, OK, Resultat, pire, seuil

JOUR = date(2026, 12, 1)


def conf(dossier=None):
    c = config.charger(environ={})
    if dossier:
        c["sorties"] = {"dossier": dossier + "/s", "sauvegardes": dossier + "/b", "rapports": dossier + "/r"}
        c["sauvegarde"]["etat"] = dossier + "/e"
    return c


class TestResultat(unittest.TestCase):
    def test_gravite(self):
        self.assertEqual(pire([OK, INCONNU, AVERTISSEMENT]), INCONNU)
        self.assertEqual(pire([INCONNU, CRITIQUE]), CRITIQUE)
        self.assertEqual(Resultat("x").code, INCONNU)  # rien vérifié n'est pas un succès

    def test_seuil(self):
        self.assertEqual([seuil(v, 80, 90) for v in (79, 80, 90)], [OK, AVERTISSEMENT, CRITIQUE])

    def test_json_sans_ecrasement(self):
        with tempfile.TemporaryDirectory() as d:
            r = Resultat("diag ad")
            r.ajouter("a", OK, "é")
            a, b = r.enregistrer(d), r.enregistrer(d)
            self.assertNotEqual(a, b)
            with open(a, encoding="utf-8") as f:
                lu = json.load(f)
            self.assertEqual(lu["code_retour"], 0)
            self.assertIn("horodatage", lu)


class TestConfig(unittest.TestCase):
    def ecrire(self, d, texte):
        chemin = os.path.join(d, "c.toml")
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(texte)
        return chemin

    def test_environnement_prioritaire(self):
        with tempfile.TemporaryDirectory() as d:
            f = self.ecrire(d, '[mysql]\nhote = "a"\nport = 1\n')
            c = config.charger(f, {"NTL_MYSQL_HOST": "b", "NTL_DC_HOSTS": "x, y"})
            self.assertEqual((c["mysql"]["hote"], c["mysql"]["port"], c["ad"]["controleurs"]), ("b", 1, ["x", "y"]))

    def test_erreurs(self):
        with tempfile.TemporaryDirectory() as d:
            for texte in ("[inconnu]\na=1", "[mysql]\nmotdepasse='x'", "[mysql]\nport='x'", "pas du toml", "[seuils]\ncpu=[90,80]"):
                with self.assertRaises(config.ErreurConfig, msg=texte):
                    config.charger(self.ecrire(d, texte), {})
        with self.assertRaises(config.ErreurConfig):
            config.charger(environ={"NTL_MYSQL_PORT": "abc"})

    def test_exemple_valide(self):
        config.charger("config.example.toml", {})

    def test_secret_absent(self):
        with self.assertRaises(config.ErreurConfig):
            config.secret(conf(), "mysql")


class TestSauvegarde(unittest.TestCase):
    def test_valeurs(self):
        v = sauvegarde.valeur_sql
        self.assertEqual(v(None, "int"), "NULL")
        self.assertEqual(v("12.50", "decimal"), "12.50")
        self.assertEqual(v("007", "varchar"), "'007'")
        self.assertEqual(v("1 OR 1", "int"), "'1 OR 1'")
        self.assertEqual(v("l'é\\\n", "varchar"), "'l\\'é\\\\\\n'")
        self.assertEqual(v(b"\x00\xff", "blob"), "0x00ff")
        self.assertEqual(v(b"", "blob"), "''")

    def test_echec_critique(self):
        with tempfile.TemporaryDirectory() as d:
            c = conf(d)
            c["mysql"].update(hote="127.0.0.1", port=1, utilisateur="x")
            c["secrets"]["mysql"] = "x"
            r = Resultat("sauvegarde sql")
            sauvegarde.sql(c, r)
            self.assertEqual(r.code, CRITIQUE)
            self.assertEqual(os.listdir(d + "/b"), [])

    def test_verifier(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "a.sql")
            with open(f, "w", encoding="utf-8", newline="\n") as h:
                h.write("SELECT 1;\n" + sauvegarde.FIN + "\n")
            with open(f + ".sha256", "w", encoding="utf-8") as h:
                h.write(sauvegarde.empreinte(f) + "  a.sql\n")
            r = Resultat("t")
            sauvegarde.verifier(conf(), r, f)
            self.assertEqual(r.code, OK)
            with open(f, "a", encoding="utf-8") as h:
                h.write("x")
            r = Resultat("t")
            sauvegarde.verifier(conf(), r, f)
            self.assertEqual(r.code, CRITIQUE)


class TestPlanification(unittest.TestCase):
    def fabriquer(self, dossier, quand, contenu="SELECT 1;\n"):
        os.makedirs(dossier, exist_ok=True)
        f = os.path.join(dossier, f"wms_{quand:%Y-%m-%d_%H%M%S}.sql")
        with open(f, "w", encoding="utf-8", newline="\n") as h:
            h.write(contenu + sauvegarde.FIN + "\n")
        e = sauvegarde.empreinte(f)
        with open(f + ".sha256", "w", encoding="utf-8") as h:
            h.write(e + "  x\n")
        with open(f + ".json", "w", encoding="utf-8") as h:
            json.dump({"horodatage": quand.astimezone().isoformat(), "sha256": e, "octets": 1, "tables": {"a": 2}}, h)
        return f

    def test_retention(self):
        fin = datetime(2026, 12, 1, 12)
        dates = [fin - timedelta(hours=h) for h in range(24 * 365)]
        g = planification.a_garder(dates, fin)
        self.assertEqual(len([d for d in g if fin - d <= timedelta(hours=48)]), 49)
        jours = {d.date() for d in g}
        self.assertTrue({(fin - timedelta(days=i)).date() for i in range(7)} <= jours)
        self.assertEqual(len({(d.year, d.month) for d in g}), 6)
        self.assertLess(len(g), 70)
        self.assertEqual(planification.a_garder([], fin), set())
        vieux = [fin - timedelta(days=900)]
        self.assertEqual(planification.a_garder(vieux, fin), set(vieux))  # la seule restante est gardée

    def test_purge_ne_touche_que_ses_fichiers(self):
        with tempfile.TemporaryDirectory() as d:
            c, b = conf(d), d + "/b"
            recent = self.fabriquer(b, datetime.now())
            vieux = [self.fabriquer(b, datetime.now() - timedelta(days=400 + i)) for i in range(30)]
            for autre in ("notes.sql", "autre_2020-01-01_000000.sql", "wms_2020-99-99_000000.sql"):
                open(os.path.join(b, autre), "w").close()
            planification.purger(c, Resultat("t"), "wms", recent)
            reste = set(os.listdir(b))
            self.assertTrue({"notes.sql", "autre_2020-01-01_000000.sql", "wms_2020-99-99_000000.sql"} <= reste)
            self.assertTrue(os.path.exists(recent))
            self.assertLess(sum(os.path.exists(f) for f in vieux), 12)
            for f in vieux:
                self.assertEqual(os.path.exists(f), os.path.exists(f + ".json"))

    def test_controle_et_etat(self):
        with tempfile.TemporaryDirectory() as d:
            c = conf(d)

            def code(fonction, *a):
                r = Resultat("t")
                fonction(c, r, *a)
                return r.code
            self.assertEqual(code(planification.controle), CRITIQUE)   # aucune sauvegarde
            self.assertEqual(code(planification.etat, "copie"), CRITIQUE)
            f = self.fabriquer(d + "/b", datetime.now())
            self.assertEqual(code(planification.controle), OK)
            self.assertEqual(code(planification.etat, "copie"), OK)
            with open(f, "a") as h:
                h.write("x")
            self.assertEqual(code(planification.controle), CRITIQUE)   # fichier modifié
            for minutes, attendu in ((30, OK), (100, AVERTISSEMENT), (300, CRITIQUE), (-60, INCONNU)):
                quand = (datetime.now() - timedelta(minutes=minutes)).astimezone().isoformat()
                planification.ecrire_etat(c, "sauvegarde", {"horodatage": quand})
                self.assertEqual(code(planification.etat, "sauvegarde"), attendu, minutes)
            with open(d + "/e/sauvegarde.json", "w") as h:
                h.write("{")
            self.assertEqual(code(planification.etat, "sauvegarde"), INCONNU)
            with self.assertRaises(config.ErreurConfig):
                planification.etat(c, Resultat("t"), "../x")

    def test_chute(self):
        c = planification.chute
        self.assertEqual(c({"a": 100}, {"a": 60}, 50), "")
        self.assertIn("40", c({"a": 100}, {"a": 40}, 50))
        self.assertIn("a : 0", c({"a": 100, "b": 5}, {"a": 0, "b": 900}, 50))  # total en hausse, table vidée
        self.assertEqual(c({"a": 4}, {"a": 1}, 50), "")
        self.assertIn("b", c({"a": 1, "b": 0}, {"a": 1}, 50))
        self.assertEqual(c({}, {"a": 1}, 50), "")
        with tempfile.TemporaryDirectory() as d:
            co = conf(d)
            planification.ecrire_etat(co, "sauvegarde", {"horodatage": datetime.now().astimezone().isoformat(), "alerte": "x"})
            r = Resultat("t")
            planification.etat(co, r, "sauvegarde")
            self.assertEqual(r.code, AVERTISSEMENT)

    def test_copie_qui_n_avance_plus(self):
        with tempfile.TemporaryDirectory() as d:
            c = conf(d)
            self.fabriquer(d + "/b", datetime.now() - timedelta(hours=10))
            planification.controle(c, Resultat("t"))
            r = Resultat("t")
            planification.etat(c, r, "copie")
            self.assertEqual(r.code, CRITIQUE)

    def test_echec_ne_purge_pas(self):
        with tempfile.TemporaryDirectory() as d:
            c = conf(d)
            vieux = [self.fabriquer(d + "/b", datetime.now() - timedelta(days=400 + i)) for i in range(30)]
            c["mysql"].update(hote="127.0.0.1", port=1, utilisateur="x")
            c["secrets"]["mysql"] = "x"
            r = Resultat("t")
            planification.auto(c, r)
            self.assertEqual(r.code, CRITIQUE)
            self.assertTrue(all(os.path.exists(f) for f in vieux))
            self.assertFalse(os.path.exists(d + "/e/sauvegarde.json"))


class TestAudit(unittest.TestCase):
    UBUNTU = [{"cycle": "24.04", "eol": "2029-05-31"}, {"cycle": "20.04", "eol": "2025-05-31", "extendedSupport": "2030-04-23"}]
    WIN = [{"cycle": "10-22h2", "eol": "2025-10-14"}, {"cycle": "10-21h2-e-lts", "eol": "2027-01-12"}, {"cycle": "7-sp1", "eol": "2020-01-14"}]
    SRV = [{"cycle": "2016", "eol": "2027-01-12"}, {"cycle": "2012-r2", "eol": "2023-10-10"}]

    def ev(self, os_, version, liste):
        return audit.evaluer(conf(), os_, version, JOUR, lambda c, i: (liste, "2026-12-01", True))

    def test_statuts(self):
        self.assertEqual(self.ev("Ubuntu", "20.04.6 LTS", self.UBUNTU)["statut"], audit.NON_SUPPORTE)
        self.assertIn("2030", self.ev("Ubuntu", "20.04", self.UBUNTU)["detail"])
        self.assertEqual(self.ev("Ubuntu", "24.04", self.UBUNTU)["statut"], audit.SUPPORTE)
        self.assertEqual(self.ev("Windows", "7", self.WIN)["statut"], audit.NON_SUPPORTE)
        self.assertEqual(self.ev("Windows", "10 22H2", self.WIN)["statut"], audit.NON_SUPPORTE)
        self.assertEqual(self.ev("Windows", "10", self.WIN)["statut"], audit.STATUT_INCONNU)  # édition ambiguë
        self.assertEqual(self.ev("Windows Server", "2016", self.SRV)["statut"], audit.BIENTOT)
        self.assertEqual(self.ev("Windows Server", "2012 R2", self.SRV)["statut"], audit.NON_SUPPORTE)
        self.assertEqual(self.ev("Windows Server", "", self.SRV)["statut"], audit.STATUT_INCONNU)
        self.assertEqual(self.ev("Truc", "1", [])["statut"], audit.STATUT_INCONNU)

    def test_jour_de_fin(self):
        self.assertEqual(audit.statut({"eol": "2026-12-01"}, JOUR, 180), audit.BIENTOT)
        self.assertEqual(audit.statut({"eol": "2026-11-30"}, JOUR, 180), audit.NON_SUPPORTE)
        self.assertEqual(audit.statut({"eol": False}, JOUR, 180), audit.SUPPORTE)

    def test_identifiants(self):
        self.assertEqual([audit.identifiant(o) for o in ("Windows Server", "Windows 10", "VMware ESXi", "Ubuntu")],
                         ["windows-server", "windows", "esxi", "ubuntu"])
        with self.assertRaises(config.ErreurConfig):
            audit.cycles(conf(), "../x")

    def test_cibles(self):
        self.assertEqual(audit.cibles_valides("192.168.10.5/24, 10.0.0.1", 1024), ["192.168.10.0/24", "10.0.0.1"])
        for mauvais in ("-oN x", "google.fr", "10.0.0.0/8", ""):
            with self.assertRaises(config.ErreurConfig, msg=mauvais):
                audit.cibles_valides(mauvais, 1024)

    def test_nmap(self):
        xml = """<nmaprun><host><status state="up"/><address addr="192.168.10.21" addrtype="ipv4"/><hostnames/>
        <ports><port protocol="tcp" portid="22"><state state="open"/><service product="OpenSSH" version="9.6p1 Ubuntu 3ubuntu13" extrainfo="Ubuntu Linux; protocol 2.0"/></port>
        <port protocol="tcp" portid="80"><state state="closed"/></port></ports></host>
        <host><status state="down"/><address addr="192.168.10.9" addrtype="ipv4"/></host></nmaprun>"""
        (t,) = audit.lire_nmap(xml)
        self.assertEqual((t["ip"], t["os"], t["ports"]), ("192.168.10.21", "Ubuntu", ["22/tcp"]))
        self.assertEqual(audit.deviner_os(["OpenSSH 10.0p2 Debian 7+deb13u4"], [])[:2], ("Debian", "13"))

    def test_csv_et_rapport(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "c.csv")
            with open(f, "w", encoding="utf-8") as h:
                h.write("Nom;IP;OS;Version\n<b>WMS</b>;1.2.3.4;Ubuntu;20.04\nDC;;Windows Server;\n")
            r = Resultat("audit csv")
            with mock.patch.object(audit, "cycles", lambda c, i: (self.UBUNTU if i == "ubuntu" else self.SRV, "2026-12-01", True)):
                audit.depuis_csv(conf(d), r, f)
            self.assertEqual(r.code, CRITIQUE)
            with open(r.fichiers[0], encoding="utf-8") as h:
                page = h.read()
            self.assertIn("&lt;b&gt;WMS", page)
            self.assertNotIn("<b>WMS", page)

    def test_hors_ligne(self):
        with tempfile.TemporaryDirectory() as d:
            c = conf(d)
            with mock.patch("urllib.request.urlopen", side_effect=OSError):
                with self.assertRaises(ConnectionError):
                    audit.cycles(c, "ubuntu")
                os.makedirs(d + "/s/cache")
                with open(d + "/s/cache/ubuntu.json", "w", encoding="utf-8") as h:
                    json.dump({"date": "2026-11-01", "cycles": self.UBUNTU}, h)
                self.assertEqual(audit.cycles(c, "ubuntu")[1:], ("2026-11-01", False))


class TestLinux(unittest.TestCase):
    def test_fiche(self):
        t = ("wms-db\n---\nPRETTY_NAME=\"Ubuntu 24.04.5 LTS\"\nID=ubuntu\n---\n3600.5 7000.0\n---\n"
             "cpu  100 0 100 800 0 0 0 0 0 0\ncpu  150 0 150 900 0 0 0 0 0 0\n---\n"
             "MemTotal:        2000 kB\nMemFree:          100 kB\nMemAvailable:    1500 kB\n---\n"
             "Filesystem 1-blocks Used Available Capacity Mounted on\n/dev/sda1 1000 600 300 67% /\n")
        f = diagnostic.analyser_linux(t)
        self.assertEqual((f["nom"], f["os"], f["cpu"]), ("wms-db", "Ubuntu 24.04.5 LTS", 50.0))
        self.assertEqual(f["disques"], [("/", 900, 300)])


class TestLigneDeCommande(unittest.TestCase):
    def lancer(self, *args, d=None):
        env = {"NTL_SORTIES": d or tempfile.gettempdir()}
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()) as s, contextlib.redirect_stderr(io.StringIO()):
            return cli.main(list(args)), s.getvalue()

    def test_codes(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.lancer("--version", d=d)[0], 0)
            self.assertEqual(self.lancer("diag", "inconnu", d=d)[0], INCONNU)  # syntaxe : jamais 2
            self.assertEqual(self.lancer("--config", "absent.toml", "diag", "ad", d=d)[0], INCONNU)
            code, sortie = self.lancer("diag", "ad", "--quiet", d=d)
            self.assertEqual((code, sortie), (INCONNU, ""))
            self.assertEqual(json.loads(self.lancer("sauvegarde", "verifier", "--fichier", "absent", "--json", d=d)[1])["code_retour"], CRITIQUE)

    def test_panne_interne(self):
        f = next(f for f in FONCTIONS if f.action == "ad")
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            casse = f._replace(appel=mock.Mock(side_effect=ZeroDivisionError("x")))
            self.assertEqual(cli.executer(casse, conf(d), {}), INCONNU)


class TestMenu(unittest.TestCase):
    def test_parcours(self):
        from ntl_systoolbox.menu import menu
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.input", side_effect=["9", "2", "3", "absent.sql", "0", "0"]), \
                contextlib.redirect_stdout(io.StringIO()) as s:
            self.assertEqual(menu(conf(d)), CRITIQUE)
        self.assertIn("Choix invalide", s.getvalue())


if __name__ == "__main__":
    unittest.main()
