"""Urgence du 14/12 : remet dans la wantlist Discogs les éditions retirées par erreur (liste remettre_14_12.txt)."""
import os, time, urllib.request, urllib.error
TOKEN = os.environ['DISCOGS_TOKEN'].strip()
ok = ko = 0
for r in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'remettre_14_12.txt')).read().split():
    req = urllib.request.Request(f'https://api.discogs.com/users/sebreaze/wants/{r}', method='PUT',
                                 headers={'Authorization': f'Discogs token={TOKEN}', 'User-Agent': 'VinylesDeSeb/1.0', 'Content-Length': '0'})
    for essai in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30):
                ok += 1
                break
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(30)
                continue
            print('échec', r, e.code)
            ko += 1
            break
        except Exception as e:
            time.sleep(5)
    time.sleep(1.2)
print(f'{ok} éditions remises dans la wantlist, {ko} échecs')
