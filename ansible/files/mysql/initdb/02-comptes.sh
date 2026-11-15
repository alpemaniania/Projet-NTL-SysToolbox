#!/bin/bash
# Comptes de la base WMS, crees au premier demarrage du conteneur.
# Les mots de passe viennent des variables d'environnement (fichier .env).
set -eo pipefail

mysql -uroot -p"${MYSQL_ROOT_PASSWORD}" <<SQL
CREATE USER IF NOT EXISTS 'wms_app'@'%'           IDENTIFIED BY '${WMS_APP_PASSWORD}';
GRANT SELECT, INSERT, UPDATE, DELETE ON wms.* TO 'wms_app'@'%';

CREATE USER IF NOT EXISTS 'ntl_backup'@'%'        IDENTIFIED BY '${NTL_BACKUP_PASSWORD}';
GRANT SELECT, SHOW VIEW, TRIGGER, LOCK TABLES, EVENT ON wms.* TO 'ntl_backup'@'%';

CREATE USER IF NOT EXISTS 'zbx_monitor'@'172.31.0.%' IDENTIFIED BY '${ZBX_MONITOR_PASSWORD}';
GRANT REPLICATION CLIENT, PROCESS, SHOW DATABASES, SHOW VIEW ON *.* TO 'zbx_monitor'@'172.31.0.%';
SQL
