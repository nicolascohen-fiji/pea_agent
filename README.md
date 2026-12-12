# PEA Assistant

Tableau de bord personnel pour suivre un PEA BoursoBank : positions, ordres, analyse du
marché et recommandations chiffrées. Les recommandations ne constituent pas un conseil en
investissement.

## Lancer en local

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\streamlit run app.py
```

Tests : `python test_recommandations.py`, `test_marche.py`, `test_interface.py`, `test_moteur.py`.

## Déployer sur Streamlit Community Cloud

1. Publiez le dossier sur GitHub dans un dépôt **privé**. Le fichier `.gitignore` exclut déjà
   votre base (`data/*.db`) et vos secrets ; vérifiez qu'aucun fichier personnel n'est publié.
2. Sur [share.streamlit.io](https://share.streamlit.io), créez une application : dépôt,
   branche, fichier principal `app.py`. Dans « Advanced settings », choisissez Python 3.12 ou 3.13.
3. **Protégez l'accès** (l'application affiche vos données financières). Deux options :
   - dans le menu « Share » de l'application : *Only specific people can view this app*
     (le plus simple, sans configuration) ;
   - ou connexion intégrée à l'application : collez dans « Settings > Secrets » le contenu de
     `.streamlit/secrets.toml.example` complété (identifiants OAuth Google, `allowed_emails`).
4. Au premier lancement la base est vide : importez vos positions (Réglages) ou restaurez une
   sauvegarde (Réglages > Sauvegarde et compte).

**Les fichiers ne sont pas conservés** sur Community Cloud : la base est remise à zéro à chaque
redémarrage ou redéploiement. Téléchargez une sauvegarde régulièrement (Réglages > Sauvegarde et
compte) et restaurez-la après un redémarrage. Pour une base permanente, utilisez Docker avec un
volume (ci-dessous).

Les cours viennent de Yahoo Finance, qui limite parfois les requêtes issues des serveurs
partagés : si des cours manquent, relancez l'analyse un peu plus tard.

## Déployer avec Docker (base persistante)

```powershell
docker build -t pea-assistant .
docker run -p 8501:8501 -v pea-data:/data pea-assistant
```

Le volume `pea-data` conserve la base (`PEA_DATA_DIR=/data`). Placez l'application derrière une
connexion (section `[auth]` des secrets, montés dans `/app/.streamlit/secrets.toml`) avant de
l'exposer sur Internet.

## Sources de données

- Cours, indices, secteurs des ETF : Yahoo Finance (`yfinance`).
- Actualités : flux RSS de Google Actualités.
- ETF éligibles PEA : DCA Tracker (CC BY 4.0), relevé du 14/10/2026 (`data/etf-eligibles-pea.csv`).
- Contenu des ETF (principales lignes, nombre de valeurs) : fiches mensuelles publiées par
  l'émetteur (Amundi en priorité), lues automatiquement.
