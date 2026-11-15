-- Base WMS factice de NordTransit Logistics (labo MSPR).
-- Exécuté automatiquement par le conteneur MySQL au premier démarrage (volume vide).
SET NAMES utf8mb4;
SET SESSION cte_max_recursion_depth = 10000;
CREATE DATABASE IF NOT EXISTS wms CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE wms;

CREATE TABLE sites (
  id TINYINT UNSIGNED PRIMARY KEY, code VARCHAR(8) NOT NULL UNIQUE,
  nom VARCHAR(50) NOT NULL, ville VARCHAR(50) NOT NULL, reseau VARCHAR(18) NOT NULL
) ENGINE=InnoDB;
INSERT INTO sites VALUES
  (1,'SIEGE','Siege social','Lille','192.168.10.0/24'),
  (2,'WH1','Entrepot Lens','Lens','192.168.20.0/24'),
  (3,'WH2','Entrepot Valenciennes','Valenciennes','192.168.30.0/24'),
  (4,'WH3','Entrepot Arras','Arras','192.168.40.0/24'),
  (5,'CDK','Cross-dock saisonnier','Hauts-de-France','192.168.50.0/24');

CREATE TABLE transporteurs (
  id SMALLINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  nom VARCHAR(60) NOT NULL, code_edi VARCHAR(12) NOT NULL UNIQUE
) ENGINE=InnoDB;
INSERT INTO transporteurs (nom, code_edi) VALUES
  ('Transports Nordiques','TRN01'),('Express Artois','EXA02'),
  ('Flandres Fret','FLF03'),('Opale Logistique','OPL04');

CREATE TABLE articles (
  id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY, sku VARCHAR(20) NOT NULL UNIQUE,
  libelle VARCHAR(100) NOT NULL, poids_kg DECIMAL(8,2) NOT NULL
) ENGINE=InnoDB;
INSERT INTO articles (sku, libelle, poids_kg)
WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n WHERE i < 500)
SELECT CONCAT('SKU-', LPAD(i, 5, '0')), CONCAT('Article ', i), ROUND(0.2 + RAND(i) * 30, 2) FROM n;

CREATE TABLE stock (
  site_id TINYINT UNSIGNED NOT NULL, article_id INT UNSIGNED NOT NULL,
  quantite INT UNSIGNED NOT NULL, emplacement VARCHAR(12) NOT NULL,
  PRIMARY KEY (site_id, article_id),
  FOREIGN KEY (site_id) REFERENCES sites(id), FOREIGN KEY (article_id) REFERENCES articles(id)
) ENGINE=InnoDB;
INSERT INTO stock (site_id, article_id, quantite, emplacement)
SELECT s.id, a.id, FLOOR(RAND(s.id * 1000 + a.id) * 500), CONCAT(s.code, '-', LPAD(a.id MOD 200, 3, '0'))
FROM sites s CROSS JOIN articles a WHERE s.code <> 'SIEGE';

CREATE TABLE expeditions (
  id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY, numero VARCHAR(20) NOT NULL UNIQUE,
  site_id TINYINT UNSIGNED NOT NULL, transporteur_id SMALLINT UNSIGNED NOT NULL,
  date_expedition DATETIME NOT NULL, nb_colis SMALLINT UNSIGNED NOT NULL,
  poids_total_kg DECIMAL(10,2) NOT NULL,
  statut ENUM('preparee','expediee','livree','incident') NOT NULL,
  FOREIGN KEY (site_id) REFERENCES sites(id),
  FOREIGN KEY (transporteur_id) REFERENCES transporteurs(id),
  INDEX idx_date (date_expedition)
) ENGINE=InnoDB;
INSERT INTO expeditions (numero, site_id, transporteur_id, date_expedition, nb_colis, poids_total_kg, statut)
WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n WHERE i < 5000)
SELECT CONCAT('EXP-2026-', LPAD(i, 6, '0')), 2 + (i MOD 4), 1 + (i MOD 4),
       TIMESTAMP('2026-01-02 05:30:00') + INTERVAL (i * 83) MINUTE,
       1 + FLOOR(RAND(i) * 40), ROUND(5 + RAND(i + 7) * 900, 2),
       CASE WHEN i MOD 20 = 0 THEN 'incident' WHEN i > 4900 THEN 'preparee'
            WHEN i > 4700 THEN 'expediee' ELSE 'livree' END
FROM n;
