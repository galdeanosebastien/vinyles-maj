# Vinyles de Seb, mise à jour automatique

Scripts qui mettent à jour le catalogue de l'app « Vinyles » (collection Discogs, pochettes, nouveautés, recommandations, titres suivis), puis l'envoient sur le serveur.

Secrets du dépôt : `DISCOGS_TOKEN` (jeton Discogs), `SFTP_SERVEUR`, `SFTP_UTILISATEUR`, `SFTP_MOT_DE_PASSE` (hébergement), et `CLE_MAJ` (facultatif, pour les écoutes Spotify).

Il met aussi en ligne le dépôt privé `sites-ionos` (workflow « Mettre en ligne », secret `SITES_TOKEN` en lecture seule).
