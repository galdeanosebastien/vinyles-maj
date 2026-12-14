#!/usr/bin/env python3
"""Vinyles de Seb : construit catalogue.json (envoyé ensuite sur le serveur, dans vinyles/data/).

Sans jeton Discogs : catalogue à partir de base.json (relevé du 3 décembre 2026).
Avec DISCOGS_TOKEN : collection à jour, pochettes, photos d'artistes et nouveautés vinyle.
"""
import datetime as dt
import hashlib
from collections import Counter
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

import extras

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = ICI
SORTIE = os.path.join(ICI, 'catalogue.json')   # envoyé ensuite sur le serveur (action catalogue-maj)
BASE = os.path.join(ICI, 'base.json')
ETAT = os.path.join(ICI, 'etat.json')
JOURNAL = os.path.join(ICI, 'journal.txt')
UTILISATEUR = 'sebreaze'
RETRAITS_WL = False   # retraits de la wantlist Discogs : coupés le 14/12 (retraits par erreur), à rétablir après correction
TOKEN = os.environ.get('DISCOGS_TOKEN', '').strip()
PARIS = ZoneInfo('Europe/Paris')
MAINTENANT = dt.datetime.now(PARIS)
AUJ = MAINTENANT.date()
LIMITE = (AUJ - dt.timedelta(days=365)).isoformat()   # nouveautés : 12 derniers mois
MODE = os.environ.get('MODE', 'complet')   # 'collection' : synchro rapide de la collection seulement
BUDGET = float(os.environ.get('BUDGET_MIN', '300')) * 60  # temps max d'appels Discogs par lancement
PART_TITRES = 0.6 if os.environ.get('MODE', 'complet') == 'collection' else 0.45   # part du temps pour les titres (badges)
DEBUT = time.time()
log_lignes = []


def log(*a):
    s = ' '.join(str(x) for x in a)
    print(s, flush=True)
    log_lignes.append(s)


def norm(s):
    s = unicodedata.normalize('NFD', s or '')
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn').lower().replace('&', ' and ')
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]+', ' ', s)).strip()


def core(s):
    return norm(re.sub(r'\([^)]*\)|\[[^\]]*\]', ' ', s or ''))


EDITION = re.compile(r'\b(deluxe|edition|editie|remaster(ed)?|anniversary|anniversaire|reissue|reedition|expanded|special|limited|'
                     r'collector s?|version|vinyl|vinyle|lp|2lp|3lp|colou?red|picture disc|\d+(st|nd|rd|th|e|eme))\b')


def core2(s):
    """Titre « d'album » : sans mentions d'édition (réédition = même album).
    Les parenthèses ne sont retirées que si elles parlent d'édition : « (Dark-Side Mixes) » ou « (Live) » restent."""
    def garde(m):
        dedans = norm(m.group(0))
        reste = re.sub(r'\s+', ' ', EDITION.sub(' ', dedans)).strip()
        return ' ' if not re.sub(r'\b(19|20)\d\d\b', '', reste).strip() else ' ' + dedans + ' '
    t = re.sub(r'\([^)]*\)|\[[^\]]*\]', garde, s or '')
    c = EDITION.sub(' ', norm(t))
    return re.sub(r'\s+', ' ', c).strip() or core(s)


def nom_propre(n):
    return re.sub(r'\s*\(\d+\)$', '', n or '').rstrip('*').strip()


def q(s):
    return urllib.parse.quote_plus(s)


def titre_propre(t):
    c = re.split(r'\s+(?:[ÉE]dition|Vinyles?\b|Exclusivit[ée]|Coffret|R[ée]{1,2}dition|Deluxe|\d+(?:e|[èe]me|th)\s+Anniv)', t or '', maxsplit=1, flags=re.I)[0].strip(' -–:')
    return c or t


def lien_fnac(artiste, titre):
    return 'https://www.fnac.com/SearchResult/ResultList.aspx?Search=' + q(f'{artiste} {titre} vinyle')


# ---------------------------------------------------------------- Discogs
_dernier = [0.0]
_429 = [0]


class Epuise(Exception):
    pass


def api(chemin, **params):
    if time.time() - DEBUT > BUDGET:
        raise Epuise()
    url = 'https://api.discogs.com' + chemin + ('?' + urllib.parse.urlencode(params) if params else '')
    for essai in range(5):
        attente = 1.1 - (time.time() - _dernier[0])
        if attente > 0:
            time.sleep(attente)
        _dernier[0] = time.time()
        req = urllib.request.Request(url, headers={
            'Authorization': f'Discogs token={TOKEN}',
            'User-Agent': 'VinylesDeSeb/1.0 +https://sebastien-galdeano.com/vinyles/'})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                reste = r.headers.get('X-Discogs-Ratelimit-Remaining')
                if reste is not None and reste.isdigit() and int(reste) < 4:
                    time.sleep(12)               # on laisse la fenêtre d'une minute se vider plutôt que de prendre des 429
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _429[0] += 1
                time.sleep(20)
                continue
            if e.code in (404, 403):
                return None
            if e.code == 401:
                log('Jeton Discogs refusé (401) : vérifie le secret DISCOGS_TOKEN')
                sys.exit(1)
            time.sleep(5)
        except Exception:
            time.sleep(5)
    return None


def collection():
    out, page = [], 1
    while True:
        j = api(f'/users/{UTILISATEUR}/collection/folders/0/releases', per_page=100, page=page)
        if not j:
            break
        for it in j.get('releases', []):
            b = it.get('basic_information', {})
            out.append({
                'r': b.get('id'), 'm': b.get('master_id') or 0, 't': b.get('title', ''),
                'da': (it.get('date_added') or '')[:10],
                'g': b.get('genres') or [], 's': b.get('styles') or [],
                'y': str(b.get('year') or ''), 'th': b.get('thumb') or '', 'im': b.get('cover_image') or '',
                'a': [str(x.get('id')) for x in b.get('artists', []) if x.get('id')],
                'an': [x.get('name', '') for x in b.get('artists', [])]})
        if page >= j.get('pagination', {}).get('pages', 1):
            break
        page += 1
    return out


def sorties_entite(lid, pages_max):
    """Compilations vinyle d'une série ou d'un label (soirée, festival, label…), de la plus récente à la plus ancienne."""
    out, vus, page = [], set(), 1
    while page <= pages_max:
        j = api(f'/labels/{lid}/releases', sort='year', sort_order='desc', per_page=100, page=page)
        if not j:
            break
        for it in j.get('releases', []):
            f = it.get('format') or ''
            if (it.get('artist') or '').strip() not in ('Various', 'Various Artists') or not ('Vinyl' in f or 'LP' in f):
                continue
            c = core2(it.get('title', ''))
            if c in vus:
                continue
            vus.add(c)
            out.append({'id': it.get('id'), 'ty': 'release', 'mr': None, 't': it.get('title', ''),
                        'y': str(it.get('year') or ''), 'th': it.get('thumb') or '', 'f': f})
        if page >= j.get('pagination', {}).get('pages', 1):
            break
        page += 1
    return out


def entites_various(poss, etat):
    """Disques « Various » de la collection : rangés sous leur série (Defected In The House, About:Berlin…) ou leur label."""
    cache = etat.setdefault('entites', {})
    out = []
    for p in poss:
        if p['a'] and p['a'][0] in ('194', '355'):
            rid = str(p['r'])
            if rid not in cache and TOKEN:
                try:
                    r = api(f'/releases/{rid}')
                except Epuise:
                    r = None
                if r:
                    ent = [e for e in (r.get('series') or []) + (r.get('labels') or [])
                           if e.get('id') and not re.search(r'not on label|no label', e.get('name', ''), re.I)]
                    cache[rid] = [f"l{ent[0]['id']}", ent[0].get('name', '')] if ent else ['', '']
            e = cache.get(rid)
            if e and e[0]:
                p = dict(p, a=[e[0]], an=[e[1]])
        out.append(p)
    return out


def sorties_artiste(aid, pages_max):
    """Sorties principales (rôle Main) de l'artiste, de la plus récente à la plus ancienne."""
    if aid.startswith('l'):
        return sorties_entite(aid[1:], min(pages_max, 10))
    out, page = [], 1
    while page <= pages_max:
        j = api(f'/artists/{aid}/releases', sort='year', sort_order='desc', per_page=100, page=page)
        if not j:
            break
        for it in j.get('releases', []):
            if it.get('role') != 'Main':
                continue
            out.append({'id': it.get('id'), 'ty': it.get('type'), 'mr': it.get('main_release'),
                        't': it.get('title', ''), 'y': str(it.get('year') or ''), 'th': it.get('thumb') or '',
                        'f': it.get('format') or '', 'h': ((it.get('stats') or {}).get('community') or {}).get('in_collection') or 0})
        if page >= j.get('pagination', {}).get('pages', 1):
            break
        page += 1
    return out


EXCLUS = re.compile(r'\b(Single|Maxi-Single|Promo|Unofficial Release|Test Pressing|Transcription)\b', re.I)


def evaluer(s):
    """Une sortie récente : est-ce un album vinyle (pas un maxi) ? Renvoie sa date de sortie et sa pochette."""
    rid = s['mr'] if s['ty'] == 'master' else s['id']
    vinyle = None
    if s['ty'] == 'master':
        v = api(f"/masters/{s['id']}/versions", format='Vinyl', per_page=25)
        if not v or not v.get('versions'):
            return None
        vers = v['versions']
        vinyle = vers[0]
        rid = vinyle.get('id') or rid
    r = api(f'/releases/{rid}')
    if not r:
        return None
    fmts = r.get('formats') or []
    if not any(f.get('name') == 'Vinyl' for f in fmts):
        return None
    desc = ' '.join(' '.join(f.get('descriptions') or []) for f in fmts)
    if EXCLUS.search(desc) or (('12"' in desc or '7"' in desc) and not re.search(r'\b(LP|Album|Compilation)\b', desc)):
        return None
    date = (r.get('released') or s['y'] or '').strip()
    if re.fullmatch(r'\d{4}-00-00', date):
        date = date[:4]
    date = date.replace('-00', '')
    img = ''
    for im in r.get('images') or []:
        img = im.get('uri150') or im.get('uri') or ''
        if img:
            break
    comp = 'Compilation' in desc
    return {'d': date, 'th': img or s['th'], 'ty': 'C' if comp else 'A'}


def recos_auto(aid, sorties, noms_coll):
    """Albums vinyle récents et populaires du même style, d'artistes absents de la collection."""
    master = next((s for s in sorties if s['ty'] == 'master'), None)
    if not master:
        return []
    m = api(f"/masters/{master['id']}") or {}
    styles, genres = m.get('styles') or [], m.get('genres') or []
    if not styles and not genres:
        return []
    vus, out = set(), []
    for annee in (AUJ.year, AUJ.year - 1, AUJ.year - 2):
        params = dict(type='master', format='Vinyl', year=str(annee), per_page=50)
        if styles:
            params['style'] = styles[0]
        else:
            params['genre'] = genres[0]
        j = api('/database/search', **params) or {}
        res = sorted(j.get('results') or [], key=lambda r: -((r.get('community') or {}).get('have') or 0))
        for r in res:
            titre = r.get('title') or ''
            if ' - ' not in titre:
                continue
            artiste, album = titre.split(' - ', 1)
            artiste = nom_propre(artiste)
            if norm(artiste) in noms_coll or norm(artiste) in vus or artiste.lower() in ('various', 'divers'):
                continue
            vus.add(norm(artiste))
            out.append({'a': artiste, 't': album, 'p': '', 'u': lien_fnac(artiste, album), 'th': r.get('thumb') or r.get('cover_image') or '',
                        'y': str(r.get('year') or ''), 'res': 1 if len(out) >= 2 else 0})
            if len(out) >= 4:
                return out
    return out


# ---------------------------------------------------------------- albums ajoutés à la main (lien Discogs ou Fnac)
SERVEUR_API = 'https://sebastien-galdeano.com/vinyles/api.php'


def ajouts_en_attente():
    try:
        req = urllib.request.Request(SERVEUR_API + '?action=ajouts', headers={'User-Agent': 'VinylesDeSeb/1.0'})
        with urllib.request.urlopen(req, timeout=30) as r:
            j = json.load(r)
        return [a for a in j.get('ajouts', []) if a.get('id') and a.get('url')]
    except Exception as e:
        log('Ajouts : liste illisible', e)
        return []


MOTS_FNAC = re.compile(r'\b(vinyle|vinyles|album|lp|2lp|3lp|edition|limitee|collector|coffret|exclusivite|fnac|inclus|'
                       r'couleur|colore|deluxe|reedition|picture|disc|cd|maxi|single|33|tours|ex)\b')


def resoudre_ajout(url):
    """Lien Discogs ou Fnac -> l'album (master si possible) et son artiste principal."""
    m = re.search(r'/(master|release)/(\d+)', url)
    if m and 'discogs.com' in url:
        if m.group(1) == 'master':
            mid, rel = int(m.group(2)), None
        else:
            rel = api(f'/releases/{m.group(2)}') or {}
            mid = rel.get('master_id') or 0
        if mid:
            j = api(f'/masters/{mid}') or {}
            if not j:
                return None
            cle, t, y, arts, ims = f'm{mid}', j.get('title', ''), str(j.get('year') or ''), j.get('artists') or [], j.get('images') or []
            dg = f'https://www.discogs.com/master/{mid}'
        else:
            if not rel:
                return None
            cle, t, y, arts, ims = f"r{m.group(2)}", rel.get('title', ''), str(rel.get('year') or ''), rel.get('artists') or [], rel.get('images') or []
            dg = f"https://www.discogs.com/release/{m.group(2)}"
    elif 'fnac.com' in url:
        bouts = [b for b in urllib.parse.urlparse(url).path.split('/') if b]
        slug = max((b for b in bouts if re.search(r'[A-Za-z]{3}', b) and not re.fullmatch(r'[a-z]{1,2}\d+', b)), key=len, default='')
        texte = re.sub(r'\s+', ' ', MOTS_FNAC.sub(' ', norm(slug.replace('-', ' ')))).strip()
        if len(texte) < 3:
            return None
        res = (api('/database/search', q=texte, type='master', format='Vinyl', per_page=5) or {}).get('results') or []
        if not res:
            res = (api('/database/search', q=texte, type='master', per_page=5) or {}).get('results') or []
        if not res:
            return None
        return resoudre_ajout(f"https://www.discogs.com/master/{res[0]['id']}")
    else:
        return None
    arts = [a for a in arts if str(a.get('id')) not in ('194', '355')]
    if not arts:
        # compilation « Various » : rangée sous sa série (Tomorrowland, Ministry of Sound…) ou, à défaut, son label
        src = rel if rel else (api(f"/releases/{(api(f'/masters/{mid}') or {}).get('main_release')}") or {})
        ent = (src.get('series') or []) + (src.get('labels') or [])
        ent = [e for e in ent if e.get('id') and not re.search(r'not on label|no label', e.get('name', ''), re.I)]
        if not ent:
            return None
        arts = [{'id': f"l{ent[0]['id']}", 'name': ent[0].get('name', '')}]
    th = next((i.get('uri150') or i.get('uri') for i in ims if i.get('uri150') or i.get('uri')), '')
    return {'k': cle, 'aid': str(arts[0]['id']), 'an': arts[0].get('name', ''), 't': t, 'y': y, 'th': th, 'dg': dg}


def titres_album(j):
    """Titres d'un album Discogs (sans les intitulés de faces ni les sous-parties vides)."""
    out = []
    for t in j.get('tracklist') or []:
        if t.get('type_') == 'heading':
            continue
        if t.get('sub_tracks') and t.get('type_') == 'index':
            out += [x.get('title', '') for x in t['sub_tracks'] if x.get('title')]
        elif t.get('title'):
            out.append(t['title'])
    return out


VERSION = re.compile(r'\b(live|remix|mix|rmx|acoustic|acoustique|unplugged|demo|instrumental|edit|version|remaster(ed)?|mono|stereo|bonus|\d{4})\b', re.I)


def titre_base(t):
    """Titre comparable : sans parenthèses, crochets ni « - Remastered 2011 », sans accents ni ponctuation."""
    t = re.sub(r'[\(\[][^\)\]]*[\)\]]', ' ', t)
    t = re.sub(r'\s[-–]\s.*$', ' ', t) if VERSION.search(t.split(' - ', 1)[-1]) else t
    return norm(t)


def nature_version(t, album_live):
    """« live » ou « remix » si ce titre n'est pas la version studio."""
    x = t.lower()
    if album_live or re.search(r'\blive\b|unplugged|en concert', x):
        return 'live'
    if re.search(r'remix|\bmix\b|rmx|\bedit\b|rework|dub\b', x) and 'radio edit' not in x:
        return 'remix'
    return ''


def doublons(titres, album_titre, possedes):
    """possedes : [(titre d'album, [titres])]. Renvoie le résumé « déjà chez toi » si au moins 20 % des titres y sont."""
    if len(titres) < 3:
        return None
    chez = {}
    for at, tl in possedes:
        for t in tl:
            b = titre_base(t)
            if len(b) >= 2:
                chez.setdefault(b, [])
                if at not in chez[b]:
                    chez[b].append(at)
    live = bool(re.search(r'\blive\b|en concert|unplugged', album_titre, re.I))
    deja, nouveaux, vus = [], [], set()
    for t in titres:
        b = titre_base(t)
        if not b or b in vus:
            continue
        vus.add(b)
        if b in chez:
            deja.append([t, chez[b], nature_version(t, live)])
        else:
            nouveaux.append(t)
    total = len(deja) + len(nouveaux)
    p = round(100 * len(deja) / total) if total else 0
    if p < 20:
        return None
    return {'p': p, 'n': total, 'd': deja, 'nv': nouveaux, 'a': len({a for x in deja for a in x[1]})}


def ref_discogs(m, par_titre, refs=None):
    """Référence Discogs d'un album (m123 = master, r456 = release) pour aller chercher sa grande pochette."""
    if refs and refs.get(m['k']):
        return refs[m['k']]
    if re.fullmatch(r'[mr]\d+', m['k']):
        return m['k']
    s = par_titre.get(core(m['t']))
    return (('m' if s['ty'] == 'master' else 'r') + str(s['id'])) if s else ''


def cle_reco_app(a, t):
    """Même clé que l'app pour une recommandation (rk dans app.js)."""
    x = unicodedata.normalize('NFD', (a + ' ' + t).lower())
    x = ''.join(ch for ch in x if unicodedata.category(ch) != 'Mn')
    return 'rc:' + re.sub(r'[^a-z0-9]+', ' ', x).strip()


def synchro_wantlist(M, etat, srv, poss, arts_base, refs, attente, remettre_seul=False):
    """« Je veux » de l'app <-> wantlist Discogs, dans les deux sens, album par album (même master = même album).
    Ajouté d'un côté -> ajouté de l'autre ; retiré d'un côté (après une synchro) -> retiré de l'autre."""
    D = extras.wantlist(M)
    if D is None:
        return
    ms = etat.setdefault('master_de_rel', {})

    def ident_rel(r):
        if (D.get(r) or {}).get('m'):
            m = D[r]['m']
        elif r in ms:
            m = ms[r]
        elif r in D:
            m = 0
        else:
            m = ms[r] = (api(f'/releases/{r}') or {}).get('master_id') or 0
        return f'm{m}' if m else f'r{r}'
    # recos : clé de l'app -> référence Discogs trouvée par la recherche
    rc = {}
    for b in list(arts_base.values()) + [{'r': v} for v in etat.get('reco_api', {}).values()]:
        for r in b.get('r', []):
            rf = refs.get('rc|' + norm(r['a'] + ' ' + titre_propre(r['t'])))
            if rf:
                rc[cle_reco_app(r['a'], titre_propre(r['t']))] = rf
    for x in etat.get('pour_toi', []) + etat.get('sp_artistes', []) + etat.get('sp_albums', []) + etat.get('sp_titres', []):
        rc[cle_reco_app(x['a'], x['t'])] = x['ref']
    # albums venus de la wantlist : leur clé dans l'app correspond à cette édition-là
    cle_vers_rel, possedes_wl = {}, []
    for ida, res in etat.get('ajouts_res', {}).items():
        if ida.startswith('wl') and isinstance(res, dict) and res.get('k'):
            cle_vers_rel.setdefault(res['k'], ida[2:])
    for k, (r, o) in etat.get('cle_app_wl', {}).items():   # clé sous laquelle l'app range vraiment l'album
        cle_vers_rel.setdefault(k, r)
        if o:
            possedes_wl.append(k)   # déjà dans ta collection : compté comme présent des deux côtés

    def ident_cle(k):
        if k in cle_vers_rel:
            return ident_rel(cle_vers_rel[k])
        rf = refs.get(k) or rc.get(k) or (k if re.fullmatch(r'[mr]\d+', k) else '')
        if not rf:
            return ''
        return rf if rf[0] == 'm' else ident_rel(rf[1:])

    X = set()   # albums que tu as écartés dans l'app (✕)
    for k, v in srv['veux'].items():
        if v == -1:
            i = ident_cle(k)
            if i:
                X.add(i)
    X -= {ident_cle(k) for k, v in srv['veux'].items() if v == 1}   # voulu sous une autre clé : pas écarté
    # ✕ confirmés : posés depuis plus de 24 h (un ✕ annulé dans la foulée ne vide pas ta wantlist)
    limite = (MAINTENANT - dt.timedelta(hours=24)).isoformat()
    X_murs = set()
    for k, v in srv['veux'].items():
        if v == -1 and str(srv.get('ecarte_le', {}).get(k, '9999')) < limite:
            i = ident_cle(k)
            if i in X:
                X_murs.add(i)
    # remise en place des envies retirées par erreur de la wantlist (avant le 06/12), sauf celles écartées depuis
    rem = etat.setdefault('wl_a_remettre', [])
    try:   # liste complémentaire déposée dans le dépôt : relue entière à chaque nouvelle version du fichier
        contenu = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'a_remettre.txt')).read()
        empreinte = hashlib.sha1(contenu.encode()).hexdigest()
        if etat.get('wl_remettre_version') != empreinte:
            for r in contenu.split():
                if r.isdigit() and r not in rem:
                    rem.append(r)
            etat['wl_remettre_version'] = empreinte
    except OSError:
        pass
    etat.pop('wl_remettre_lus', None)
    remis = 0
    for r in list(rem):
        try:
            if r in D or ident_rel(r) in X:
                rem.remove(r)
                continue
            if extras.appel(M, 'PUT', f'/users/{UTILISATEUR}/wants/{r}'):
                rem.remove(r)
                remis += 1
                log('Wantlist Discogs : remis', r)
        except Epuise:
            break
    if remis or rem:
        log('Wantlist :', remis, 'remis sur Discogs,', len(rem), 'encore à remettre ; synchro au prochain passage')
        return
    if remettre_seul:
        return
    Did = {}
    for r in D:
        Did.setdefault(ident_rel(r), []).append(r)
    A = {}
    for k, v in list(srv['veux'].items()) + [(k, 1) for k in possedes_wl]:
        if v == 1:
            i = ident_cle(k)
            if i:
                A.setdefault(i, k)
    S = set(etat.get('wl_sync2', []))
    Dset, Aset = set(Did), set(A)
    X -= Aset   # un même album voulu sous une clé et écarté sous une autre : on le garde
    final = ((Aset | (Dset - S)) - ((S - Dset) | (S - Aset))) - X
    refus = sorted((Dset & X_murs) - Aset)   # écartés dans l'app depuis plus de 24 h : retirés de Discogs aussi
    final -= set(refus)
    ajout_d, retrait_d = sorted(final - Dset), sorted(Dset - final - X)
    ajout_app, retrait_app = sorted(final - Aset), sorted(Aset - final)
    # garde-fou : jamais de grand ménage d'un coup sur Discogs
    if len(retrait_d) > 15:
        log('Wantlist : ', len(retrait_d), 'retraits demandés, trop pour être sûrs : rien n\'est retiré de Discogs')
        final |= set(retrait_d)
        retrait_d = []
    ok = set()
    for i in ajout_d[:60]:
        r = i[1:] if i[0] == 'r' else str((api(f'/masters/{i[1:]}') or {}).get('main_release') or '')
        if r and extras.appel(M, 'PUT', f'/users/{UTILISATEUR}/wants/{r}'):
            ok.add(i)
            log('Wantlist Discogs : ajouté', A.get(i), r)
    if not RETRAITS_WL:   # 14/12 : retraits suspendus le temps de comprendre des retraits par erreur ; on note seulement
        for i in retrait_d + refus[:60]:
            cles_x = [k for k, v in srv['veux'].items() if v == -1 and ident_cle(k) == i][:3]
            cles_a = [(k, cle_vers_rel.get(k), ident_cle(k)) for k in srv['veux'] if srv['veux'][k] == 1 and cle_vers_rel.get(k) in Did[i]][:3]
            log('Wantlist (pas retiré, suspendu) :', i, Did[i][:3], 'écarté via', cles_x, '| voulu', cles_a, '| retrait_d' if i in retrait_d else '| refus',
                '| dans S' if i in S else '')
        retrait_d, refus = [], []
    for i in retrait_d + refus[:60]:
        for r in Did[i]:
            if extras.appel(M, 'DELETE', f'/users/{UTILISATEUR}/wants/{r}'):
                log('Wantlist Discogs : retiré', A.get(i, i), r)
    # côté app : les albums ajoutés sur Discogs arrivent comme un ajout par lien (artiste et albums compris)
    ids = []
    for i in ajout_app:
        r = Did[i][0]
        ida = f'wl{r}'
        if ida not in etat['ajouts_res']:
            try:
                res = resoudre_ajout(f'https://www.discogs.com/release/{r}')
            except Epuise:
                break
            etat['ajouts_res'][ida] = res or {'err': 1}
            if res:
                etat['suivis'][res['aid']] = res['an']
        if not etat['ajouts_res'][ida].get('err'):
            ids.append(ida)
    etat['wl_maj'] = {'id': MAINTENANT.strftime('%Y%m%d%H%M'), 'ajouter': ids, 'retirer': [A[i] for i in retrait_app]}
    etat['wl_attente'] = (len(ajout_d) - len(ok)) + sum(1 for i in ajout_app if f'wl{Did[i][0]}' not in ids)   # pas encore passés de l'autre côté
    # synchronisé = vu des deux côtés (les albums tout juste importés le seront au passage suivant)
    etat['wl_sync2'] = sorted(((Aset & Dset) | ok) & final)
    log(f'Wantlist : {len(ajout_d)} envoyés sur Discogs, {len(retrait_d) + len(refus[:60])} retirés de Discogs, '
        f'{len(ids)} venus de Discogs, {len(retrait_app)} retirés de l\'app')


# ---------------------------------------------------------------- construction
def fmt_prix(c):
    """[valeur, devise, jour] -> « 25,40 € » (rien si pas d'estimation)."""
    if not c or not c[0]:
        return ''
    v = f"{c[0]:.2f}".replace('.', ',')
    return f"{v} €" if c[1] in ('EUR', '') else f"{v} {c[1]}"


def titres_catalogue(etat, srv, poss):
    """« Je veux » un titre : chaque titre avec les vinyles trouvés (ou en cours de recherche)."""
    own = {f"m{p['m']}" for p in poss if p.get('m')} | {f"r{p['r']}" for p in poss if p.get('r')}
    out = []
    for tid, d in ((srv or {}).get('titres') or {}).items():
        c = etat.get('titres_res', {}).get(tid)
        res = []
        for x in (c or {}).get('res', []):
            aid = (c or {}).get('aid') if not x['c'] and norm(x['a']) == norm(d['a']) else ''
            res.append({'k': x['ref'], 't': x['t'], 'a': x['a'], 'y': x['y'], 'th': x['th'], 'im': x['th'], 'c': x['c'], **({'aid': aid} if aid else {}),
                        'o': 1 if x['ref'] in own else 0, 'dg': f"https://www.discogs.com/{'master' if x['ref'][0] == 'm' else 'release'}/{x['ref'][1:]}",
                        'u': lien_fnac(x['a'] if x['a'] != 'Various' else d['a'], x['t']),
                        'sp': 'https://open.spotify.com/search/' + urllib.parse.quote(f"{d['a']} {d['t']}"),
                        **({'px': fmt_prix(etat['prix_dg'][x['ref']])} if fmt_prix(etat.get('prix_dg', {}).get(x['ref'])) else {})})
        out.append({'id': tid, 'a': d['a'], 't': d['t'], 'etat': 'cherche' if c is None else 'ok' if res else 'rien',
                    'nv': (c or {}).get('nv', []), 'le': (c or {}).get('le', 0), 'res': res})
    return out


def charger(p, defaut):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return defaut


def main():
    base = charger(BASE, {})
    etat = charger(ETAT, {'evalues': {}, 'nouveautes': [], 'images': {}, 'sorties': {}, 'init': False})
    etat.setdefault('evalues', {})
    etat.setdefault('nouveautes', [])
    etat.setdefault('images', {})
    etat.setdefault('sorties', {})
    etat.setdefault('miss_api', {})
    etat.setdefault('suivis', {})        # artistes ajoutés à la main (via un album ajouté dans « Je veux »)
    etat.setdefault('ajouts_res', {})
    arts_base = base.get('artistes', {})
    ajoutes = []

    # 0. albums ajoutés à la main dans l'app
    attente = ajouts_en_attente() if TOKEN else []
    M = sys.modules[__name__]
    srv = extras.serveur(M) if TOKEN else None
    refs = etat.setdefault('refs', {})
    if srv and etat.get('wl_a_remettre'):
        try:   # d'abord : remettre sur Discogs les envies retirées par erreur
            synchro_wantlist(M, etat, srv, [], arts_base, refs, [], remettre_seul=True)
        except Epuise:
            log('Wantlist : temps écoulé pendant la remise en place')
    if srv:   # liens Discogs corrigés dans l'app : ils donnent la bonne fiche (pochette, titres)
        etat['dg_forces'] = sorted(srv['dg'])
        for k, u in srv['dg'].items():
            r = extras.ref_depuis_lien(u)
            if r and refs.get(k) != r:
                refs[k] = r
                for cache in ('pistes', 'grandes', 'petites'):
                    etat.get(cache, {}).pop(r, None)
    for a in attente:
        if a['id'] in etat['ajouts_res']:
            continue
        try:
            r = resoudre_ajout(a['url'])
        except Epuise:
            break
        etat['ajouts_res'][a['id']] = r or {'err': 1}
        if r:
            etat['suivis'][r['aid']] = r['an']
            log('Album ajouté :', r['an'], '-', r['t'])
        else:
            log('Album ajouté introuvable :', a['url'])

    # artiste mis en favori depuis la fiche d'un titre, pas encore dans l'app : on le suit (toute sa discographie)
    if srv:
        for aid in sorted(srv['fav']):
            if aid in arts_base or aid in etat['suivis'] or aid in ('194', '355') or not aid.isdigit():
                continue
            try:
                j = api(f'/artists/{aid}') or {}
            except Epuise:
                break
            except Exception:
                continue
            if j.get('name'):
                etat['suivis'][aid] = re.sub(r'\s*\(\d+\)$', '', j['name'])
                log('Artiste suivi (favori) :', etat['suivis'][aid])

    # 1. collection
    poss = None
    if TOKEN:
        try:
            poss = collection()
            log('Collection Discogs :', len(poss), 'disques')
        except Epuise:
            poss = None
    if not poss:
        poss = [{'r': p['r'], 'm': 0, 't': p['t'], 'y': p['y'], 'th': '', 'im': '', 'a': p['a'], 'an': []}
                for p in base.get('possedes', [])]
        if etat.get('possedes'):
            poss = etat['possedes']
    else:
        etat['possedes'] = poss
    poss = entites_various(poss, etat)

    noms = {aid: a['n'] for aid, a in arts_base.items()}
    for p in poss:
        for aid, an in zip(p['a'], p.get('an') or [''] * len(p['a'])):
            if aid not in noms and aid not in ('194', '355') and an:
                noms[aid] = an
    principaux = []
    for p in poss:
        if p['a'] and p['a'][0] not in ('194', '355') and p['a'][0] not in principaux:
            principaux.append(p['a'][0])
    for aid, an in etat['suivis'].items():
        noms.setdefault(aid, an)
        if aid not in principaux:
            principaux.append(aid)
    artistes_ids = [a for a in principaux if a in noms]

    # 2. Discogs : photos, sorties, nouveautés
    if TOKEN:
        premier = not etat.get('init')
        try:
            # 0) titres que tu veux (« Je veux » un titre) : les vinyles qui les contiennent
            if srv and srv.get('titres'):
                own_refs = {f"m{p['m']}" for p in poss if p.get('m')} | {f"r{p['r']}" for p in poss if p.get('r')}
                nv = extras.chercher_titres(M, etat, srv['titres'], own_refs, AUJ, DEBUT + BUDGET * 0.15)
                log('Titres voulus :', len(srv['titres']), 'suivis,', len(nv), 'nouveaux vinyles')
            # 1) titres de chaque album (badges « déjà chez toi ») et grandes pochettes : en premier
            gr = etat.setdefault('grandes', {})
            pe = etat.setdefault('petites', {})
            if os.environ.get('GRANDES', '1') == '1':
                # + liste des titres (pour repérer les titres déjà chez toi) : tes disques d'abord, puis les nouveautés
                pis = etat.setdefault('pistes', {})
                a_moi = {f"r{p['r']}" for p in poss}
                an_moi = {f"r{p['r']}": ', '.join(p.get('an') or []) for p in poss}
                # ordre : pochettes que tu as corrigées, ta collection, nouveautés, albums de tes artistes (badges), puis suggestions
                cles = [refs[k] for k in (srv or {}).get('dg', {}) if refs.get(k)] + list(a_moi) + [n['k'] for n in etat['nouveautes']]
                apres = [x['k'] for x in etat.get('speciales', {}).values()]
                apres += [x['ref'] for x in etat.get('pour_toi', []) + etat.get('sp_albums', []) + etat.get('sp_titres', []) if x.get('ref')]
                sans_ref = []
                for aid in artistes_ids:
                    pt = {core(x['t']): x for x in reversed(etat['sorties'].get(aid, []))}
                    for m in (arts_base.get(aid, {}).get('miss') or []) + etat['miss_api'].get(aid, []):
                        rf = ref_discogs(m, pt, refs)
                        if rf:
                            cles.append(rf)
                        elif m['k'] not in refs:
                            sans_ref.append((m['k'], nom_propre(noms.get(aid, '')), m['t']))
                    for r in arts_base.get(aid, {}).get('r', []) + etat.get('reco_api', {}).get(aid, []):
                        ck = 'rc|' + norm(r['a'] + ' ' + titre_propre(r['t']))
                        if refs.get(ck):
                            cles.append(refs[ck])
                        elif ck not in refs:
                            sans_ref.append((ck, r['a'], r['t']))
                def lire(k):
                    j = api(f"/{'masters' if k[0] == 'm' else 'releases'}/{k[1:]}") or {}
                    ims = j.get('images') or []
                    prim = next((i for i in ims if i.get('type') == 'primary'), ims[0] if ims else {})
                    if k not in a_moi:
                        gr[k] = prim.get('uri') or ''
                        pe[k] = prim.get('uri150') or ''
                    aa = an_moi.get(k) or ', '.join(re.sub(r'\s*\(\d+\)$', '', x.get('name', '')) for x in (j.get('artists') or []))
                    pis[k] = extras.titres_album(j, aa)
                # albums ajoutés à la main ou venus de ta wantlist (rangés sous leur référence Discogs)
                cles += [r['k'] for r in etat.get('ajouts_res', {}).values()
                         if isinstance(r, dict) and re.fullmatch(r'[mr]\d+', str(r.get('k', '')))]
                cles += apres
                for k in dict.fromkeys(cles):
                    if time.time() - DEBUT > BUDGET * PART_TITRES:
                        log('Titres : la suite au prochain passage (temps réservé au reste)')
                        break
                    if not re.fullmatch(r'[mr]\d+', k):
                        continue
                    vieux = k in pis and pis[k] and not isinstance(pis[k][0], list)   # ancien format, sans interprète
                    if k in pis and not vieux and (k in gr or k in a_moi):
                        continue
                    lire(k)
                # puis les pochettes manquantes : albums sans référence Discogs, cherchés une fois
                for ck, artiste, titre in [x for x in sans_ref if not x[0].startswith('rc|')]:
                    if time.time() - DEBUT > BUDGET * PART_TITRES:
                        break
                    refs[ck] = extras.chercher_ref(M, artiste, titre)
                    if refs[ck] and refs[ck] not in pis:
                        lire(refs[ck])
                for ck, artiste, titre in [x for x in sans_ref if x[0].startswith('rc|')]:
                    if time.time() - DEBUT > BUDGET * PART_TITRES:
                        break
                    refs[ck] = extras.chercher_ref(M, artiste, titre)
                    if refs[ck] and refs[ck] not in pis:
                        lire(refs[ck])
            # 2) synchro « Je veux » <-> wantlist Discogs
            if srv:
                synchro_wantlist(M, etat, srv, poss, arts_base, refs, attente)
            # 3) artistes : nouveautés, puis découverte des nouveaux artistes
            for i, aid in enumerate(artistes_ids):
                if MODE == 'collection' and aid in etat['sorties'] and aid in etat['images'] and \
                        (aid in arts_base or aid in etat['miss_api']):
                    continue
                if aid not in etat['images']:
                    j = api(f'/labels/{aid[1:]}' if aid.startswith('l') else f'/artists/{aid}')
                    im = ''
                    if j:
                        for x in j.get('images') or []:
                            if x.get('type') == 'primary' or not im:
                                im = x.get('uri150') or x.get('uri') or im
                    etat['images'][aid] = im
                nouveau = aid not in etat['sorties']
                if nouveau and time.time() - DEBUT > BUDGET * 0.9:
                    continue   # nouveaux artistes : la suite au prochain passage, pour garder du temps (wantlist, titres)
                # toutes les sorties au premier passage (pour les pochettes), puis la 1re page chaque jour
                pages = 30 if aid not in etat['sorties'] else 1
                fraiches = sorties_artiste(aid, pages)
                if pages > 1 or aid not in etat['sorties']:
                    etat['sorties'][aid] = [{'id': s['id'], 'ty': s['ty'], 't': s['t'], 'y': s['y'], 'th': s['th']}
                                           for s in fraiches]
                else:
                    connus = {(s['ty'], s['id']) for s in etat['sorties'][aid]}
                    etat['sorties'][aid] = [{'id': s['id'], 'ty': s['ty'], 't': s['t'], 'y': s['y'], 'th': s['th']}
                                           for s in fraiches if (s['ty'], s['id']) not in connus] + etat['sorties'][aid]
                # nouvel artiste (ajouté sur Discogs depuis) : sa discographie vinyle, sans les maxis
                if aid not in arts_base and aid not in etat['miss_api']:
                    miss = []
                    for s in fraiches[:80]:
                        if aid.startswith('l'):   # série / label : le format de la liste suffit (LP de compilation)
                            if re.search(r'\bLP\b|Album', s['f']) and not re.search(r'Single|Promo|Unofficial', s['f']):
                                miss.append({'k': f"r{s['id']}", 't': s['t'], 'y': s['y'], 'ty': 'C'})
                            continue
                        if s['ty'] != 'master':
                            continue
                        ev = evaluer(s)
                        if ev:
                            miss.append({'k': ('m' if s['ty'] == 'master' else 'r') + str(s['id']), 't': s['t'], 'y': s['y'], 'ty': ev['ty']})
                    etat['miss_api'][aid] = miss
                    log('Nouvel artiste :', noms.get(aid), '-', len(miss), 'albums vinyle')
                if MODE == 'collection' and not nouveau:
                    continue
                # nouveautés : sorties de l'année en cours et de l'an dernier pas encore examinées
                annee_min = AUJ.year - 1
                for s in fraiches:
                    if not s['y'].isdigit() or int(s['y']) < annee_min:
                        if s['y'].isdigit():
                            break
                        continue
                    if s['ty'] == 'release' and s['f'] and 'Vinyl' not in s['f'] and 'LP' not in s['f']:
                        continue
                    cle = ('m' if s['ty'] == 'master' else 'r') + str(s['id'])
                    if cle in etat['evalues']:
                        continue
                    ev = evaluer(s)
                    etat['evalues'][cle] = 1 if ev else 0
                    if not ev:
                        continue
                    d = ev['d'] or s['y']
                    if (len(d) >= 10 and d < LIMITE) or (len(d) < 10 and d[:4].isdigit() and int(d[:4]) < AUJ.year - 1):
                        continue
                    n = {'k': cle, 'a': aid, 't': s['t'], 'd': d, 'y': d[:4], 'th': ev['th'], 'ty': ev['ty'],
                         'dg': f"https://www.discogs.com/{'master' if s['ty'] == 'master' else 'release'}/{s['id']}",
                         'vu_le': AUJ.isoformat()}
                    etat['nouveautes'].append(n)
                    if not premier and not nouveau:
                        ajoutes.append(n)
                        log('Nouveauté :', noms.get(aid), '-', s['t'], d)
                if i % 25 == 0:
                    log(f'{i + 1}/{len(artistes_ids)} artistes')
            # pochettes des recommandations (une seule fois chacune)
            ri = etat.setdefault('reco_img', {})
            for aid in (artistes_ids if MODE != 'collection' else []):
                for r in arts_base.get(aid, {}).get('r', []):
                    cle = norm(r['a'] + ' ' + titre_propre(r['t']))
                    if cle in ri:
                        continue
                    j = api('/database/search', q=f"{r['a']} {titre_propre(r['t'])}", type='master', per_page=1)
                    res = (j or {}).get('results') or []
                    ri[cle] = (res[0].get('thumb') or res[0].get('cover_image') or '') if res else ''
            # pochettes en grand (plein écran) : une fois par album, les envies et les nouveautés d'abord
            noms_coll = {norm(nom_propre(n)) for n in noms.values()}
            favs = (srv or {}).get('fav', set())
            # éditions spéciales des albums des favoris (possédés ou voulus)
            if srv:
                mpa = {}
                for p in poss:
                    if p.get('m') and p['a'] and p['a'][0] in favs:
                        mpa.setdefault(p['a'][0], []).append((p['m'], p['t']))
                for aid in favs:
                    for m in (arts_base.get(aid, {}).get('miss') or []) + etat['miss_api'].get(aid, []):
                        rf = refs.get(m['k']) or m['k']
                        if rf.startswith('m') and srv['veux'].get(m['k']) == 1:
                            mpa.setdefault(aid, []).append((int(rf[1:]), m['t']))
                spec_jour = extras.speciales(M, etat, favs, mpa, noms)
            # recommandations croisées : artistes similaires (Deezer) à plusieurs des tiens
            sp = extras.ecoutes_spotify(M, RACINE) if srv else None
            ecoutes = {norm(x['n']): x['p'] for x in (sp or {}).get('top') or []}
            if srv and (MODE != 'collection' or not etat.get('pour_toi') or (sp and not etat.get('sp_vu'))):
                muets = srv.get('muet', set())
                etat['pour_toi'] = extras.recos_croisees(M, etat, [(a, nom_propre(noms[a])) for a in artistes_ids if a not in muets],
                                                         noms_coll, favs, ecoutes=ecoutes)
                log('Pour toi :', len(etat['pour_toi']), 'albums')
            if sp and (MODE != 'collection' or not etat.get('sp_vu')):
                cores_coll = {}
                for p in poss:
                    for an in (p.get('an') or []) + [noms[x] for x in p['a'] if x in noms]:
                        cores_coll.setdefault(norm(nom_propre(an)), set()).add(core2(p['t']))
                deja = lambda a, t: core2(t) in cores_coll.get(norm(nom_propre(a)), set())
                idx_sp = extras.index_collection(M, poss, etat.get('pistes', {}))
                a_moi_p = lambda a, t: extras.cle_titre(M, a, t.split(' - ')[0]) in idx_sp
                etat['sp_artistes'], etat['sp_albums'], etat['sp_titres'] = extras.spotify_suggestions(M, etat, sp, noms_coll, deja, piste_a_moi=a_moi_p)
                etat['sp_vu'] = AUJ.isoformat()
                log('Spotify :', len(etat['sp_artistes']), 'artistes écoutés sans vinyle,', len(etat['sp_albums']), 'albums sauvegardés,',
                    len(etat['sp_titres']), 'albums de titres très écoutés')
            # année de sortie des recommandations (une seule fois chacune)
            ry = etat.setdefault('reco_an', {})
            for aid in artistes_ids:
                for r in arts_base.get(aid, {}).get('r', []) + etat.get('reco_api', {}).get(aid, []):
                    cle = norm(r['a'] + ' ' + titre_propre(r['t']))
                    if cle in ry or r.get('y'):
                        continue
                    j = api('/database/search', q=f"{r['a']} {titre_propre(r['t'])}", type='master', per_page=1)
                    res = (j or {}).get('results') or []
                    ry[cle] = str(res[0].get('year') or '') if res else ''
            # au moins une recommandation pour les artistes qui n'en ont pas (nouveaux artistes compris)
            ra = etat.setdefault('reco_api', {})
            noms_coll = {norm(nom_propre(n)) for n in noms.values()}
            for aid in artistes_ids:
                if arts_base.get(aid, {}).get('r') or aid in ra:
                    continue
                ra[aid] = recos_auto(aid, etat['sorties'].get(aid, []), noms_coll)
                log('Recos auto :', noms.get(aid), [r['a'] + ' - ' + r['t'] for r in ra[aid]])
            if MODE != 'collection':
                etat['init'] = True
            # prix estimés Discogs (VG+) des albums sans prix Fnac : après tout le reste
            if srv:
                ancien_cat = charger(SORTIE, {})
                etat['prix_statut'] = extras.prix_discogs(M, etat, extras.candidats_prix(ancien_cat, srv['veux']), AUJ,
                                                          DEBUT + BUDGET * 0.97)
        except Epuise:
            log('Temps écoulé : la suite au prochain passage')
    else:
        log('Pas de jeton Discogs : catalogue construit à partir du relevé de base')

    # 3. catalogue
    par_artiste = {}
    for p in poss:
        for aid in p['a']:
            par_artiste.setdefault(aid, []).append(p)
    masters_poss = {p['m'] for p in poss if p.get('m')}
    cores_poss = {}
    for p in poss:
        for aid in p['a']:
            cores_poss.setdefault(aid, set()).add(core2(p['t']))

    def possede(aid, titre, master=0):
        c = core2(titre)
        if master and master in masters_poss:
            return True
        for oc in cores_poss.get(aid, ()):
            if c == oc or (len(c) >= 5 and oc.startswith(c)) or (len(oc) >= 5 and c.startswith(oc)):
                return True
        return False

    nouv_cles = set()
    sortie_art = []
    forces = set(etat.get('dg_forces', []))
    badges = [0, 0]   # albums dont on connaît les titres / albums à vérifier
    poch = [0, 0]     # pochettes à charger / introuvables sur Discogs
    pistes = etat.get('pistes', {})
    M = sys.modules[__name__]
    idx_titres = extras.index_collection(M, poss, pistes)

    def reco_extra(r):
        """Pour une reco : grande pochette et titres déjà chez toi (sur tes compilations)."""
        rf = etat.get('refs', {}).get('rc|' + norm(r['a'] + ' ' + titre_propre(r['t'])))
        out = {}
        if rf:
            if etat.get('grandes', {}).get(rf):
                out['im'] = etat['grandes'][rf]
            d = extras.doublons(M, pistes.get(rf), r['t'], r['a'], None, idx_titres, compter_tout=True) if pistes.get(rf) else None
            if d:
                out['dbl'] = d
        return out
    res_ajouts = {}
    cle_wl = etat.setdefault('cle_app_wl', {})
    ids_attente = {a['id'] for a in attente}
    for aid in artistes_ids:
        nom = nom_propre(noms[aid])
        b = dict(arts_base.get(aid) or {'miss': etat['miss_api'].get(aid, []), 'r': []})
        if not b.get('r'):
            b['r'] = etat.get('reco_api', {}).get(aid, [])
        api_list = etat['sorties'].get(aid, [])
        par_titre = {}
        for s in reversed(api_list):
            par_titre[core(s['t'])] = s
        albums, vus = [], set()
        # possédés (un par titre)
        for p in sorted(par_artiste.get(aid, []), key=lambda p: p['y'] or '9999'):
            c = core2(p['t'])
            if c in vus:
                continue
            vus.add(c)
            s = par_titre.get(core(p['t']))
            albums.append({'k': f"r{p['r']}", 't': p['t'], 'y': p['y'], 'o': 1, 'da': p.get('da', ''),
                           'th': p.get('th') or (s['th'] if s else ''), 'im': p.get('im') or '',
                           'dg': f"https://www.discogs.com/release/{p['r']}", '_h': (s or {}).get('h', 0)})
        # manquants du relevé de base
        for m in b['miss']:
            c = core2(m['t'])
            if c in vus:
                continue
            s = par_titre.get(core(m['t']))
            master = s['id'] if s and s['ty'] == 'master' else 0
            if possede(aid, m['t'], master):
                continue
            vus.add(c)
            e = {'k': m['k'], 't': m['t'], 'y': m['y'], 'o': 0, 'ty': m['ty'], 'th': s['th'] if s else '', '_h': (s or {}).get('h', 0)}
            rf = ref_discogs(m, par_titre, etat.get('refs'))
            g = etat.get('grandes', {}).get(rf)
            if g:
                e['im'] = g
            if not e['th'] or e['k'] in forces:   # pochette corrigée dans l'app : celle de la fiche choisie
                e['th'] = etat.get('petites', {}).get(rf) or g or ('' if e['k'] in forces else e['th'])
            if rf:
                e['_ref'] = rf
            e['dg'] = (f"https://www.discogs.com/{'master' if s['ty'] == 'master' else 'release'}/{s['id']}" if s else
                       'https://www.discogs.com/fr/search/?type=all&q=' + q(f"{nom} {m['t']}"))
            if rf and ('/search/' in e['dg'] or e['k'] in forces):
                e['dg'] = f"https://www.discogs.com/{'master' if rf[0] == 'm' else 'release'}/{rf[1:]}"
            e['fu'] = m.get('fu') or lien_fnac(nom, m['t'])
            if m.get('fp'):
                e['fp'] = m['fp']
            albums.append(e)
        # nouveautés de l'artiste
        for n in etat['nouveautes']:
            if n['a'] != aid:
                continue
            c = core2(n['t'])
            own = possede(aid, n['t'], int(n['k'][1:]) if n['k'].startswith('m') else 0)
            nouv_cles.add(n['k'])
            if c in vus:
                for e in albums:
                    if core2(e['t']) == c:
                        e['nv'] = n['k']
                        if not e.get('im') and etat.get('grandes', {}).get(n['k']):
                            e['im'] = etat['grandes'][n['k']]
                continue
            vus.add(c)
            albums.append({'k': n['k'], 't': n['t'], 'y': n['y'], 'd': n['d'], 'o': 1 if own else 0, 'ty': n['ty'],
                           'th': n['th'], 'dg': n['dg'], 'fu': lien_fnac(nom, n['t']), 'nv': n['k'], '_ref': n['k'],
                           **({'im': etat['grandes'][n['k']]} if etat.get('grandes', {}).get(n['k']) else {})})
        # albums ajoutés à la main : toujours présents, sous la clé de l'album déjà listé s'il y est
        for ida, r in etat['ajouts_res'].items():   # gardés pour toujours, même une fois rangés dans « Je veux »
            if r.get('err') or r['aid'] != aid:
                continue
            c = core2(r['t'])
            deja = next((e for e in albums if e['k'] == r['k'] or core2(e['t']) == c), None)
            if not deja:
                deja = {'k': r['k'], 't': r['t'], 'y': r['y'], 'o': 0, 'ty': 'A', 'th': r['th'], 'dg': r['dg'],
                        'fu': lien_fnac(nom, r['t'])}
                albums.append(deja)
                vus.add(c)
            if ida in ids_attente or ida.startswith('wl'):
                res_ajouts[ida] = {'k': deja['k'], 'o': deja.get('o', 0)}
            if ida.startswith('wl'):   # pour la synchro : clé de l'album dans l'app <-> édition de ta wantlist
                cle_wl[deja['k']] = [ida[2:], deja.get('o', 0)]
        # titres déjà chez toi (même artiste ; compilations citées à part)
        for e in albums:
            rf = e.pop('_ref', None) or etat.get('refs', {}).get(e['k']) or (e['k'] if re.fullmatch(r'[mr]\d+', e['k']) else '')
            if not e.get('o') and not e.get('th'):   # pochette encore à charger (ou à chercher)
                if (rf and rf not in pistes) or (not rf and e['k'] not in etat.get('refs', {})):
                    poch[0] += 1
                else:
                    poch[1] += 1
            if rf and not e.get('o') and fmt_prix(etat.get('prix_dg', {}).get(rf)):
                e['px'] = fmt_prix(etat['prix_dg'][rf])
            if e.get('o') or not rf:
                continue
            badges[1] += 1
            if rf not in pistes:
                continue
            badges[0] += 1
            if not pistes.get(rf):
                continue
            dbl = extras.doublons(M, pistes[rf], e['t'], nom, aid, idx_titres)
            if dbl:
                e['dbl'] = dbl
        albums.sort(key=lambda e: (e.get('d') or e['y'] or '0000'), reverse=True)
        sortie_art.append({'id': aid, 'n': nom, 'im': etat['images'].get(aid, ''), 'al': albums,
                           'dl': max((p.get('da') or '' for p in par_artiste.get(aid, [])), default=''),
                           'ge': [g for g, _ in Counter(g for p in par_artiste.get(aid, []) for g in p.get('g') or []).most_common(3)],
                           'st': [x for x, _ in Counter(x for p in par_artiste.get(aid, []) for x in p.get('s') or []).most_common(5)],
                           'r': [{'a': r['a'], 't': titre_propre(r['t']), 'p': r['p'].replace('\xa0', ' '), 'u': r['u'],
                                  'th': r.get('th') or etat.get('reco_img', {}).get(norm(r['a'] + ' ' + titre_propre(r['t'])), ''),
                                  'res': r.get('res', 0),
                                  'y': r.get('y') or etat.get('reco_an', {}).get(norm(r['a'] + ' ' + titre_propre(r['t'])), ''),
                                  'sp': 'https://open.spotify.com/search/' + urllib.parse.quote(f"{r['a']} {titre_propre(r['t'])}"),
                                  **reco_extra(r)}
                                 for r in b.get('r', [])]})
    sortie_art.sort(key=lambda a: norm(re.sub(r'^(?i:the) ', '', a['n'])))
    # indice de popularité (fans Deezer + collectionneurs Discogs), relatif à chaque artiste
    pop_info = extras.popularite(M, etat, sortie_art, AUJ, float(os.environ.get('POP_MIN', '10')))

    nouveautes = []
    for n in sorted(etat['nouveautes'], key=lambda n: n['d'], reverse=True):
        nom = nom_propre(noms.get(n['a'], ''))
        own = possede(n['a'], n['t'], int(n['k'][1:]) if n['k'].startswith('m') else 0)
        nouveautes.append({'k': n['k'], 'a': n['a'], 'an': nom, 't': n['t'], 'd': n['d'], 'th': n['th'],
                           'o': 1 if own else 0, 'dg': n['dg'], 'fu': lien_fnac(nom, n['t']), 'le': n.get('vu_le', '')})

    ancien = charger(SORTIE, {})
    lancement = MAINTENANT.strftime('%Y%m%d%H%M')
    spec_nouv = [x for x in etat.get('speciales', {}).values() if x.get('le') == AUJ.isoformat() and extras.SPECIAL.search(x.get('f', ''))]
    # pour décider des prochains passages : encore du travail en attente ?
    etat['dernier_run'] = MAINTENANT.isoformat(timespec='minutes')
    if MODE == 'complet':
        etat['dernier_complet'] = AUJ.isoformat()
    pis_ = etat.get('pistes', {})
    etat['travail'] = bool(badges[0] < badges[1] or any(etat['refs'].get(k) not in pis_ for k in forces if etat['refs'].get(k))
                           or etat.get('wl_a_remettre') or (pop_info['cle'] and pop_info['a_faire']))
    if badges[1] and badges[0] >= badges[1] and not etat.get('badges_fini'):
        etat['badges_fini'] = AUJ.isoformat()
        log('Badges : tous les albums ont leurs titres')
    log(f'Badges : titres connus pour {badges[0]} albums sur {badges[1]}')
    cat = {'maj': MAINTENANT.isoformat(timespec='minutes'), 'run': lancement if (ajoutes or spec_nouv) else ancien.get('run', lancement),
           'nouv_du_jour': len(ajoutes) if ajoutes else ancien.get('nouv_du_jour', 0),
           'jeton': bool(TOKEN), 'artistes': sortie_art, 'nouveautes': nouveautes,
           'ajouts': {**{a['id']: {'err': 1} for a in attente if (etat['ajouts_res'].get(a['id']) or {}).get('err')}, **res_ajouts},
           'pour_toi': [{**{k: v for k, v in x.items() if k not in ('pistes', 'poids')},
                         'u': lien_fnac(x['a'], x['t']), 'dg': f"https://www.discogs.com/master/{x['ref'][1:]}",
                         'sp': 'https://open.spotify.com/search/' + urllib.parse.quote(f"{x['a']} {x['t']}"),
                         **({'dbl': d} if (d := extras.doublons(M, pistes.get(x['ref']) or x.get('pistes'), x['t'], x['a'], None,
                                                                idx_titres, compter_tout=True)) else {})}
                        for x in etat.get('pour_toi', [])],
           'speciales': [{**x, 'fu': lien_fnac(x['an'], x['t'] + ' ' + x['ed'].split(' · ')[0])} for x in extras.speciales_affichees(etat)],
           'sp_artistes': [{**{k: v for k, v in x.items() if k not in ('pistes', 'poids')}, 'u': lien_fnac(x['a'], x['t']),
                            'dg': f"https://www.discogs.com/master/{x['ref'][1:]}",
                            'sp': 'https://open.spotify.com/search/' + urllib.parse.quote(f"{x['a']} {x['t']}")} for x in etat.get('sp_artistes', [])],
           'sp_albums': [{**{k: v for k, v in x.items() if k != 'spl'}, 'u': lien_fnac(x['a'], x['t']),
                          'dg': f"https://www.discogs.com/{'master' if x['ref'][0] == 'm' else 'release'}/{x['ref'][1:]}",
                          'sp': x.get('spl') or 'https://open.spotify.com/search/' + urllib.parse.quote(f"{x['a']} {x['t']}"),
                          **({'dbl': d} if (d := extras.doublons(M, pistes.get(x['ref']), x['t'], x['a'], None, idx_titres, compter_tout=True)) else {})}
                         for x in etat.get('sp_albums', []) + etat.get('sp_titres', [])],
           'badges': {'f': badges[0], 't': badges[1], 'fini': etat.get('badges_fini', '')},
           'attente': {'poch': poch[0], 'poch_x': poch[1],
                       'poch_corr': sum(1 for k in forces if etat['refs'].get(k) and etat['refs'][k] not in etat.get('pistes', {})),
                       'artistes': sum(1 for a in artistes_ids if a not in etat['sorties']),
                       'wl': etat.get('wl_attente', 0) + len(etat.get('wl_a_remettre', [])),
                       'pop': pop_info['a_faire'], 'pop_cle': pop_info['cle'],
                       'prix': sum(1 for r in extras.candidats_prix(charger(SORTIE, {}), (srv or {}).get('veux', {}))
                                   if not etat.get('prix_dg', {}).get(r)),
                       'prix_refus': etat.get('prix_statut') == 'refus'},
           'titres': titres_catalogue(etat, srv, poss),
           'titres_notif': etat.get('titres_notif', []),
           'wl': {'id': etat.get('wl_maj', {}).get('id', ''), 'retirer': etat.get('wl_maj', {}).get('retirer', []),
                  'ajouter': [res_ajouts[i]['k'] for i in etat.get('wl_maj', {}).get('ajouter', []) if i in res_ajouts and not res_ajouts[i].get('o')]}}
    for r in cat.get('pour_toi', []) + cat.get('sp_artistes', []) + cat.get('sp_albums', []):
        if r.get('ref') and fmt_prix(etat.get('prix_dg', {}).get(r['ref'])):
            r['px'] = fmt_prix(etat['prix_dg'][r['ref']])
    extras.popularite_recos(M, etat, cat.get('pour_toi', []) + cat.get('sp_artistes', []) + cat.get('sp_albums', [])
                            + [r for a in cat['artistes'] for r in a['r']], AUJ)
    os.makedirs(os.path.dirname(SORTIE), exist_ok=True)
    with open(SORTIE, 'w') as f:
        json.dump(cat, f, ensure_ascii=False, separators=(',', ':'))
    with open(ETAT, 'w') as f:
        json.dump(etat, f, ensure_ascii=False, separators=(',', ':'))
    if _429[0]:
        log(f'Discogs a demandé de ralentir {_429[0]} fois')
    log(f"Catalogue : {len(sortie_art)} artistes, {sum(len(a['al']) for a in sortie_art)} albums, "
        f"{len(nouveautes)} nouveautés ({len(ajoutes)} aujourd'hui)")
    with open(JOURNAL, 'w') as f:
        f.write(MAINTENANT.isoformat() + '\n' + '\n'.join(log_lignes[-200:]) + '\n')
    with open(os.path.join(ICI, 'nouv.txt'), 'w') as f:
        f.write(str(len(ajoutes)))


if __name__ == '__main__':
    main()
