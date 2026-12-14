"""Faut-il lancer une mise à jour maintenant, et laquelle ? (appelé chaque demi-heure par GitHub, dont les horaires dérivent)"""
import json, os, sys, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ici = os.path.dirname(os.path.abspath(__file__))
paris = datetime.now(ZoneInfo('Europe/Paris'))
try:
    etat = json.load(open(os.path.join(ici, 'etat.json')))
except Exception:
    etat = {}
try:
    attente = json.load(urllib.request.urlopen('https://sebastien-galdeano.com/vinyles/api.php?action=ajouts', timeout=20)).get('attente', 0)
except Exception:
    attente = 0
try:
    dernier = datetime.fromisoformat(etat.get('dernier_run', '2000-01-01T00:00+00:00'))
except ValueError:
    dernier = datetime(2000, 1, 1, tzinfo=ZoneInfo('UTC'))
depuis = paris - dernier

if paris.hour >= 8 and etat.get('dernier_complet') != paris.date().isoformat() and depuis >= timedelta(minutes=50):
    go, mode, budget = 'oui', 'complet', 50          # le grand tour du matin (nouveautés de tous tes artistes)
elif attente:
    go, mode, budget = 'oui', 'collection', 20       # un album ajouté ou « Mettre à jour maintenant »
elif etat.get('travail') and depuis >= timedelta(minutes=25):
    go, mode, budget = 'oui', 'collection', 45       # badges, pochettes ou prix encore en cours : on enchaîne
elif depuis >= timedelta(hours=1):
    go, mode, budget = 'oui', 'collection', 15       # dépôt public : minutes GitHub gratuites, on peut passer souvent
else:
    go, mode, budget = 'non', 'collection', 0
print(f'{paris:%d/%m %H:%M} : dernier passage il y a {depuis}, attente={attente}, travail={etat.get("travail")} -> {go} {mode} {budget} min', file=sys.stderr)
with open(os.environ.get('GITHUB_OUTPUT', '/dev/stdout'), 'a') as f:
    f.write(f'go={go}\nmode={mode}\nbudget={budget}\n')
