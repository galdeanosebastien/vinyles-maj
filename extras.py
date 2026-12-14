"""Vinyles : briques ajoutées à la mise à jour quotidienne (maj.py).

- lecture des réglages du serveur (favoris, envies, liens Discogs corrigés) ;
- référence Discogs des albums qui n'en ont pas (pochette et titres manquants) ;
- titres déjà chez toi, y compris sur les compilations ;
- recommandations croisées (artistes similaires Deezer, albums bien notés sur Discogs) ;
- éditions spéciales des albums des artistes favoris ;
- synchro des envies avec la wantlist Discogs.

Chaque fonction reçoit M, le module maj, pour en réutiliser les outils (api, norm, core2, log…).
"""
import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

SERVEUR_API = 'https://sebastien-galdeano.com/vinyles/api.php'
UA = {'User-Agent': 'VinylesDeSeb/1.0 +https://sebastien-galdeano.com/vinyles/'}


def lire_json(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def serveur(M):
    """Favoris, artistes coupés, envies (+1 / -1) et liens Discogs corrigés à la main dans l'app."""
    try:
        j = lire_json(SERVEUR_API + '?action=pour-maj')
        return {'fav': set(map(str, j.get('fav') or [])), 'muet': set(map(str, j.get('muet') or [])),
                'veux': {str(k): int(v) for k, v in (j.get('veux') or {}).items()}, 'dg': dict(j.get('dg') or {}),
                'ecarte_le': dict(j.get('ecarte_le') or {}), 'titres': dict(j.get('titres') or {})}
    except Exception as e:
        M.log('Réglages du serveur illisibles', e)
        return None


# ---------------------------------------------------------------- titres
def titres_album(j, artiste_album=''):
    """[[titre, interprète]] d'un album Discogs (l'interprète vient du titre, sinon de l'album)."""
    def nom(t):
        a = ' & '.join(re.sub(r'\s*\(\d+\)$', '', x.get('anv') or x.get('name', '')) for x in (t.get('artists') or []))
        return a or artiste_album
    out = []
    for t in j.get('tracklist') or []:
        if t.get('type_') == 'heading':
            continue
        if t.get('sub_tracks') and t.get('type_') == 'index':
            out += [[x.get('title', ''), nom(x) if x.get('artists') else nom(t)] for x in t['sub_tracks'] if x.get('title')]
        elif t.get('title'):
            out.append([t['title'], nom(t)])
    return out


def normaliser_pistes(v):
    """Ancien format (liste de titres) ou nouveau ([titre, interprète])."""
    return [x if isinstance(x, list) else [x, ''] for x in (v or [])]


def cle_titre(M, interprete, titre):
    return M.norm(M.nom_propre(interprete or '')) + '|' + M.titre_base(titre)


def index_collection(M, poss, pistes):
    """Tous tes titres : interprète|titre -> [(album, artistes de l'album)]."""
    idx = {}
    for p in poss:
        an = ', '.join(p.get('an') or [])
        for t, ta in normaliser_pistes(pistes.get(f"r{p['r']}")):
            k = cle_titre(M, ta or an, t)
            if len(k.split('|', 1)[1]) < 2:
                continue
            lst = idx.setdefault(k, [])
            if p['t'] not in [x[0] for x in lst]:
                lst.append((p['t'], tuple(p.get('a') or [])))
    return idx


def doublons(M, titres, album_titre, artiste, aid, idx, compter_tout=False):
    """Résumé « déjà chez toi ». Le pourcentage compte les albums du même artiste (pour une reco, tous tes albums) ;
    les compilations sont citées à part dans le détail."""
    titres = normaliser_pistes(titres)
    if len(titres) < 3:
        return None
    live = bool(re.search(r'\blive\b|en concert|unplugged', album_titre, re.I))
    deja, nouveaux, vus, albums, nb = [], [], set(), set(), 0
    for t, ta in titres:
        b = M.titre_base(t)
        if not b or b in vus:
            continue
        vus.add(b)
        trouves = idx.get(cle_titre(M, ta or artiste, t)) or idx.get(cle_titre(M, artiste, t)) or []
        memes = [a for a, aids in trouves if aid in aids]
        autres = [a for a, aids in trouves if aid not in aids]
        if memes or (compter_tout and autres):
            nb += 1
            albums.update(memes or autres)
        if memes or autres:
            deja.append([t, memes, M.nature_version(t, live), autres])
        else:
            nouveaux.append(t)
    total = len(vus)
    p = round(100 * nb / total) if total else 0
    if p < 20:
        return None
    return {'p': p, 'n': total, 'c': nb, 'd': deja, 'nv': nouveaux, 'a': len(albums), **({'x': 1} if compter_tout else {})}


# ---------------------------------------------------------------- références Discogs manquantes
def chercher_ref(M, artiste, titre, vinyle_seul=False):
    """Master (ou release) Discogs d'un album connu seulement par son titre."""
    q = f"{artiste} {M.titre_propre(titre)}"
    for extra in (({'format': 'Vinyl'},) if vinyle_seul else ({'format': 'Vinyl'}, {})):
        res = (M.api('/database/search', q=q, type='master', per_page=8, **extra) or {}).get('results') or []
        c = M.core2(titre)
        for r in res:
            t = r.get('title', '')
            ta, _, tt = t.partition(' - ')
            if M.core2(tt) == c or (len(c) >= 5 and (M.core2(tt).startswith(c) or c.startswith(M.core2(tt)))):
                return f"m{r['id']}"
    return ''


def chercher_par_piste(M, artiste, piste):
    """Album vinyle (master Discogs) qui contient ce titre : d'abord un album de l'artiste, sinon une compilation."""
    res = (M.api('/database/search', artist=artiste, track=M.titre_base(piste.split(' - ')[0]) or piste, type='master', format='Vinyl', per_page=15) or {}).get('results') or []
    def rang(r):
        f = ' '.join(r.get('format') or []).lower()
        compil = 'compilation' in f
        single = any(x in f for x in ('single', '7"', 'ep', 'maxi')) and 'lp' not in f
        return (single, compil, -int(r.get('community', {}).get('want') or 0))
    for r in sorted(res, key=rang):
        ta, _, tt = (r.get('title') or '').partition(' - ')
        if tt:
            return {'ref': f"m{r['id']}", 't': tt, 'aa': ta, 'y': str(r.get('year') or ''), 'th': r.get('cover_image') or r.get('thumb') or ''}
    return None


def ref_depuis_lien(url):
    m = re.search(r'/(master|release)/(\d+)', url or '')
    return (('m' if m.group(1) == 'master' else 'r') + m.group(2)) if m else ''


# ---------------------------------------------------------------- recommandations croisées (Deezer + Discogs)
def deezer(chemin, **params):
    url = 'https://api.deezer.com' + chemin + ('?' + urllib.parse.urlencode(params) if params else '')
    for _ in range(3):
        try:
            time.sleep(0.12)                      # Deezer : 50 requêtes / 5 s
            j = lire_json(url, 20)
            if isinstance(j, dict) and j.get('error', {}).get('code') == 4:
                time.sleep(5)
                continue
            return j
        except Exception:
            time.sleep(2)
    return {}


def similaires_deezer(M, nom, cache):
    cle = M.norm(nom)
    c = cache.get(cle)
    if c and c.get('le', 0) >= M.AUJ.toordinal() - 45:
        return c.get('rel', [])
    res = (deezer('/search/artist', q=nom, limit=5) or {}).get('data') or []
    choix = next((a for a in res if M.norm(a.get('name', '')) == cle), res[0] if res else None)
    rel = []
    if choix:
        rel = [{'n': a.get('name', ''), 'f': a.get('nb_fan', 0)}
               for a in ((deezer(f"/artist/{choix['id']}/related", limit=20) or {}).get('data') or [])]
    cache[cle] = {'le': M.AUJ.toordinal(), 'rel': rel}
    return rel


def meilleur_album(M, nom, cache):
    """L'album vinyle le plus présent dans les collections Discogs, s'il est bien noté (≥ 3,8 / 5, 5 votes)."""
    cle = M.norm(nom)
    if cle in cache and cache[cle].get('le', 0) >= M.AUJ.toordinal() - 60:
        return cache[cle].get('al')
    res = (M.api('/database/search', artist=nom, type='master', format='Vinyl', per_page=25) or {}).get('results') or []
    res = [r for r in res if M.norm(r.get('title', '').partition(' - ')[0]) == cle or cle in M.norm(r.get('title', ''))]
    res = [r for r in res if not re.search(r'\b(best of|greatest hits|collection|live|remix|singles)\b', r.get('title', ''), re.I)]
    res.sort(key=lambda r: -((r.get('community') or {}).get('have') or 0))
    al = None
    for r in res[:3]:
        m = M.api(f"/masters/{r['id']}") or {}
        rel = M.api(f"/releases/{m.get('main_release')}") if m.get('main_release') else None
        note = ((rel or {}).get('community') or {}).get('rating') or {}
        if (note.get('average') or 0) >= 3.8 and (note.get('count') or 0) >= 5:
            ims = m.get('images') or []
            al = {'a': M.nom_propre(nom), 't': m.get('title', ''), 'y': str(m.get('year') or ''), 'ref': f"m{r['id']}",
                  'th': r.get('thumb') or '', 'im': next((i.get('uri') for i in ims if i.get('uri')), ''),
                  'note': round(note['average'], 1), 'pistes': titres_album(m, M.nom_propre(nom)),
                  'st': (m.get('styles') or [])[:3]}
            break
    cache[cle] = {'le': M.AUJ.toordinal(), 'al': al}
    return al


def recos_croisees(M, etat, noms_artistes, noms_coll, favs, max_n=40, ecoutes=None):
    """Artistes similaires (Deezer) à plusieurs des tiens -> leur meilleur album vinyle bien noté."""
    cache_s = etat.setdefault('deezer_sim', {})
    cache_a = etat.setdefault('meilleurs', {})
    cand = {}
    for aid, nom in noms_artistes:
        for r in similaires_deezer(M, nom, cache_s):
            k = M.norm(r['n'])
            if not k or k in noms_coll:
                continue
            c = cand.setdefault(k, {'n': r['n'], 'f': r['f'], 'par': [], 'poids': 0})
            if nom not in c['par']:
                c['par'].append(nom)
                c['poids'] += 1.5 if aid in favs else 1
    for k, c in cand.items():   # tes écoutes Spotify comptent aussi
        if ecoutes and k in ecoutes:
            c['poids'] += 1 + ecoutes[k]
            c['sp'] = 1
    ordre = sorted(cand.values(), key=lambda c: (-c['poids'], -c['f']))
    ordre = [c for c in ordre if len(c['par']) >= 2][:max_n] or ordre[:max_n]
    out = []
    for c in ordre:
        al = meilleur_album(M, c['n'], cache_a)
        if al:
            out.append({**al, 'par': c['par'][:6], 'poids': c['poids']})
    return out


# ---------------------------------------------------------------- éditions spéciales des favoris
SPECIAL = re.compile(r'picture disc|colou?red|numbered|record store day|\brsd\b|anniversary|box set|'
                     r'splatter|marbled|clear|translucent|transparent|zoetrope|etched|\bgold\b|silver|\bred\b|\bblue\b|\bgreen\b|'
                     r'\bwhite\b|\byellow\b|\borange\b|\bpink\b|\bpurple\b|smoke|glow in|shaped', re.I)   # « Limited » seul ne suffit pas
TRAD = [(r'picture disc', 'Picture disc'), (r'record store day|\brsd\b', 'Disquaire Day'), (r'zoetrope', 'Zoetrope'),
        (r'splatter', 'Splatter'), (r'marbled', 'Marbré'), (r'clear|transparent|translucent', 'Transparent'),
        (r'colou?red|red\b|blue\b|green\b|white\b|yellow\b|orange\b|pink\b|purple\b|gold|silver|smoke', 'Couleur'),
        (r'numbered', 'Numéroté'), (r'limited', 'Édition limitée'), (r'anniversary', 'Anniversaire'),
        (r'box set', 'Coffret'), (r'deluxe', 'Deluxe'), (r'half speed', 'Half speed'), (r'glow', 'Phosphorescent')]


def etiquette(fmt):
    vus = []
    for motif, mot in TRAD:
        if re.search(motif, fmt, re.I) and mot not in vus:
            vus.append(mot)
    return ' · '.join(vus[:3])


def speciales(M, etat, favs, masters_par_artiste, noms):
    """Nouvelles versions vinyle spéciales (picture disc, couleur, limitée…) des albums des favoris."""
    sp = etat.setdefault('speciales', {})
    vu = etat.setdefault('versions_vues', {})
    nouv = []
    limite = (M.AUJ.replace(year=M.AUJ.year - 1)).isoformat()
    for aid in favs:
        for mid, titre in masters_par_artiste.get(aid, []):
            if vu.get(mid, 0) >= M.AUJ.toordinal() - 2:
                continue
            j = M.api(f'/masters/{mid}/versions', format='Vinyl', sort='released', sort_order='desc', per_page=25) or {}
            vu[mid] = M.AUJ.toordinal()
            for v in j.get('versions') or []:
                d = str(v.get('released') or '')
                if not d[:4].isdigit() or d < limite[:len(d)] or int(d[:4]) < M.AUJ.year - 1:
                    continue
                fmt = ' '.join([v.get('format') or ''] + (v.get('major_formats') or []))
                if not SPECIAL.search(fmt) or re.search(r'\b(promo|test pressing|unofficial)\b', fmt, re.I):
                    continue
                k = f"r{v['id']}"
                if k in sp:
                    continue
                nom = M.nom_propre(noms.get(aid, ''))
                sp[k] = {'k': k, 'a': aid, 'an': nom, 't': titre, 'ed': etiquette(fmt) or 'Édition spéciale', 'f': fmt[:120],
                         'd': d.replace('-00', ''), 'th': v.get('thumb') or '', 'dg': f"https://www.discogs.com/release/{v['id']}",
                         'le': M.AUJ.isoformat(), 'm': mid}
                nouv.append(sp[k])
                M.log('Édition spéciale :', nom, '-', titre, '-', sp[k]['ed'])
    # on garde 12 mois
    for k in [k for k, x in sp.items() if x.get('d', '')[:4].isdigit() and int(x['d'][:4]) < M.AUJ.year - 1]:
        del sp[k]
    return nouv


# ---------------------------------------------------------------- wantlist Discogs <-> « Je veux »
def appel(M, methode, chemin):
    """PUT / DELETE sur l'API Discogs (wantlist)."""
    req = urllib.request.Request('https://api.discogs.com' + chemin, method=methode,
                                 headers={'Authorization': f'Discogs token={M.TOKEN}', **UA, 'Content-Length': '0'})
    time.sleep(1.1)
    try:
        with urllib.request.urlopen(req, timeout=30):
            return True
    except urllib.error.HTTPError as e:
        return e.code in (404, 204)
    except Exception:
        return False


def wantlist(M):
    out, page = {}, 1
    while True:
        j = M.api(f'/users/{M.UTILISATEUR}/wants', per_page=100, page=page)
        if not j:
            return None if page == 1 else out
        for w in j.get('wants') or []:
            b = w.get('basic_information') or {}
            out[str(w['id'])] = {'m': b.get('master_id') or 0, 't': b.get('title', ''),
                                 'a': [str(x.get('id')) for x in b.get('artists') or [] if x.get('id')],
                                 'an': [x.get('name', '') for x in b.get('artists') or []]}
        if page >= (j.get('pagination') or {}).get('pages', 1):
            return out
        page += 1


def speciales_affichees(etat):
    """Une ligne par album : la version spéciale la plus récente, avec toutes les éditions repérées."""
    par = {}
    for x in etat.get('speciales', {}).values():
        if not SPECIAL.search(x.get('f', '')):
            continue
        cle = (x['a'], x.get('m'))
        if cle not in par or x['d'] > par[cle]['d']:
            eds = (par.get(cle) or {}).get('eds', [])
            par[cle] = {**x, 'eds': eds}
        for e in x['ed'].split(' · '):
            if e and e not in par[cle]['eds'] and e != 'Édition limitée':
                par[cle]['eds'].append(e)
    out = []
    for x in par.values():
        x = dict(x)
        x['ed'] = ' · '.join(x.pop('eds')[:3]) or x['ed']
        out.append(x)
    return sorted(out, key=lambda x: x['d'], reverse=True)


# ---------------------------------------------------------------- Spotify (tes écoutes, lues par ton serveur)
def ecoutes_spotify(M, racine):
    try:
        cle = os.environ.get('CLE_MAJ', '').strip()   # secret du dépôt
        if not cle:
            return None
        j = lire_json(SERVEUR_API + '?action=spotify-maj&k=' + cle, 60)
        return j if j.get('ok') and (j.get('top') or j.get('albums')) else None
    except Exception as e:
        M.log('Spotify : écoutes illisibles', e)
        return None


def spotify_suggestions(M, etat, sp, noms_coll, possede_titre, max_art=25, max_al=40, piste_a_moi=None, max_pi=30):
    """« Tu les écoutes » (artistes sans vinyle chez toi) et « Tes albums Spotify » (albums sauvegardés, pas en vinyle)."""
    cache_a = etat.setdefault('meilleurs', {})
    refs = etat.setdefault('refs', {})
    artistes = []
    for x in sp.get('top') or []:
        if len(artistes) >= max_art:
            break
        if M.norm(x['n']) in noms_coll:
            continue
        al = meilleur_album(M, x['n'], cache_a)
        if al:
            artistes.append({**al, 'pistes': [], 'poids': x['p']})
    albums = []
    for x in sp.get('albums') or []:
        if len(albums) >= max_al:
            break
        if not x.get('a') or possede_titre(x['a'], x['t']):
            continue
        ck = 'sp|' + M.norm(x['a'] + ' ' + x['t'])
        if ck not in refs:
            refs[ck] = chercher_ref(M, x['a'], x['t'], vinyle_seul=True)
        if refs[ck]:
            albums.append({'a': M.nom_propre(x['a']), 't': M.titre_propre(x['t']), 'y': x.get('y', ''), 'ref': refs[ck],
                           'th': x.get('im', ''), 'im': x.get('im', ''), 'spl': x.get('sp', '')})
    # titres très écoutés (playlists comprises) : l'album ou la compilation qui les contient
    par_piste, vus = [], {x['ref'] for x in albums}
    cache_p = etat.setdefault('sp_pistes', {})
    for x in sp.get('titres') or []:
        if len(par_piste) >= max_pi:
            break
        if x.get('p', 0) < 0.8 or (piste_a_moi and piste_a_moi(x['a'], x['t'])):
            continue   # écouté trop peu, ou titre déjà sur un de tes vinyles
        ck = M.norm(x['a'] + '|' + x['t'])
        if ck not in cache_p:
            if x.get('ty') == 'album' and x.get('al'):
                rf = chercher_ref(M, x.get('aa') or x['a'], x['al'], vinyle_seul=True)
                cache_p[ck] = {'ref': rf, 't': M.titre_propre(x['al']), 'aa': x.get('aa') or x['a'], 'y': x.get('y', ''), 'th': x.get('im', ''), 'spl': x.get('sp', '')} if rf else None
            if not cache_p.get(ck):
                cache_p[ck] = chercher_par_piste(M, x['a'], x['t'])
        al = cache_p[ck]
        if not al or al['ref'] in vus or possede_titre(al['aa'], al['t']):
            continue
        vus.add(al['ref'])
        par_piste.append({'a': M.nom_propre(al['aa']), 't': M.titre_propre(al['t']), 'y': al.get('y', ''), 'ref': al['ref'],
                          'th': al.get('th', ''), 'im': al.get('th', ''), 'spl': al.get('spl', ''), 'pi': x['t'].split(' - ')[0], 'pa': M.nom_propre(x['a'])})
    return artistes, albums, par_piste


# ---------------------------------------------------------------- popularité (Deezer + Discogs)
def fans_deezer(M, nom):
    """{titre normalisé: fans} des albums de l'artiste sur Deezer (None si Deezer ne répond pas)."""
    res = deezer('/search/artist', q=nom, limit=5)
    if not res:
        return None
    cle = M.norm(nom)
    choix = next((a for a in res.get('data') or [] if M.norm(a.get('name', '')) == cle), None)
    if not choix:
        return {}
    out, url_i = {}, 0
    for _ in range(4):   # 100 albums par page
        j = deezer(f"/artist/{choix['id']}/albums", limit=100, index=url_i)
        data = (j or {}).get('data') or []
        for al in data:
            if al.get('record_type') not in (None, 'album', 'compile', 'ep'):
                continue
            f = al.get('fans')
            if f is None:
                f = (deezer(f"/album/{al['id']}") or {}).get('fans') or 0
            for t in {M.core2(al.get('title', '')), M.core2(M.titre_base(al.get('title', '')) or al.get('title', ''))}:
                if t:
                    out[t] = max(out.get(t, 0), int(f or 0))
        if not (j or {}).get('next'):
            break
        url_i += 100
    return out


def niveau_pop(s):
    return 5 if s >= 0.8 else 4 if s >= 0.55 else 3 if s >= 0.33 else 2 if s >= 0.15 else 1


def fans_album(M, cache_a, titre):
    return cache_a.get(M.core2(titre)) or cache_a.get(M.core2(M.titre_base(titre) or titre)) or 0


def popularite(M, etat, sortie_art, auj, minutes=10):
    """Ajoute 'pop' (1 à 5) aux albums, relatif au meilleur album de l'artiste, et 'top' à son grand succès.
    Mesure : fans de l'album sur Deezer (70 %) et collectionneurs Discogs (30 %)."""
    cache = etat.setdefault('dz_fans', {})
    fin = time.time() + minutes * 60
    recents = (auj - dt.timedelta(days=90)).isoformat()
    perime = auj.toordinal() - 30
    a_faire, arret = 0, False
    for a in sortie_art:
        if a['id'].startswith('l'):
            continue
        ck = M.norm(a['n'])
        c = cache.get(ck)
        if c and c.get('le', 0) >= perime:
            continue
        if arret or time.time() > fin:
            a_faire += not c
            continue
        f = fans_deezer(M, a['n'])
        if f is None:
            arret = True   # Deezer ne répond pas : la suite au prochain passage
            a_faire += not c
            continue
        cache[ck] = {'le': auj.toordinal(), 'al': f}
    for a in sortie_art:
        c = (cache.get(M.norm(a['n'])) or {}).get('al') or {}
        vals = []
        for e in a['al']:
            h = e.pop('_h', 0) or 0
            if a['id'].startswith('l'):
                continue
            if (e.get('d') and str(e['d']) >= recents) or (not e.get('d') and str(e.get('y') or '') >= str(auj.year)):
                continue   # sorti il y a moins de 3 mois : trop tôt pour juger
            vals.append((e, fans_album(M, c, e['t']), h))
        lmax = max((l for _, l, _ in vals), default=0)
        hmax = max((h for _, _, h in vals), default=0)
        if len(vals) < 2 or (not lmax and not hmax):
            continue
        scores = []
        for e, l, h in vals:
            if not l and not h:
                continue   # introuvable sur Deezer et inconnu des collectionneurs : pas de barres plutôt qu'un faux « flop »
            sl = (l / lmax) ** 0.5 if lmax and l else None
            sh = (h / hmax) ** 0.5 if hmax else None
            sc = 0.7 * sl + 0.3 * sh if sl is not None and sh is not None else (sl if sl is not None else sh)
            scores.append((sc, e))
            e['pop'] = niveau_pop(sc)
        if not scores:
            continue
        best = max(scores, key=lambda x: x[0])
        if len(scores) >= 3 and best[0] > 0:
            best[1]['top'] = 1
    return {'a_faire': a_faire, 'cle': True}


def popularite_recos(M, etat, items, auj, minutes=3):
    """Recommandations (artistes différents) : échelle commune, d'après les fans Deezer de l'album."""
    cache = etat.setdefault('dz_fans', {})
    fin = time.time() + minutes * 60
    perime = auj.toordinal() - 30
    for r in items:
        ck = M.norm(r['a'])
        c = cache.get(ck)
        if (not c or c.get('le', 0) < perime) and time.time() < fin:
            f = fans_deezer(M, r['a'])
            if f is not None:
                cache[ck] = c = {'le': auj.toordinal(), 'al': f}
        n = fans_album(M, (c or {}).get('al') or {}, M.titre_propre(r['t']))
        if n:
            r['pop'] = 5 if n >= 200_000 else 4 if n >= 50_000 else 3 if n >= 10_000 else 2 if n >= 2_000 else 1


# ---------------------------------------------------------------- prix Discogs (estimation VG+)
ETAT_PRIX = 'Very Good Plus (VG+)'


def candidats_prix(ancien, veux):
    """Albums sans prix Fnac (pas à toi) : référence Discogs, ceux que tu veux d'abord."""
    out = []
    for a in ancien.get('artistes', []):
        for e in a.get('al', []):
            if e.get('o') or e.get('fp'):
                continue
            m = re.search(r'/(master|release)/(\d+)', e.get('dg') or '')
            if m:
                out.append((0 if veux.get(e['k']) == 1 else 1 if veux.get(e['k']) != -1 else 2, ('m' if m.group(1) == 'master' else 'r') + m.group(2)))
    for r in ancien.get('pour_toi', []) + ancien.get('sp_artistes', []) + ancien.get('sp_albums', []):
        if r.get('ref') and not r.get('p'):
            out.append((1, r['ref']))
    return [ref for _, ref in sorted(set(out))]


def prix_discogs(M, etat, refs, auj, limite):
    """Prix estimé par Discogs pour un exemplaire VG+ de l'édition vinyle la plus répandue (rafraîchi tous les 30 jours)."""
    cache = etat.setdefault('prix_dg', {})
    eds = etat.setdefault('prix_ed', {})
    perime = auj.toordinal() - 30
    faits = vides = 0
    for ref in dict.fromkeys(refs):
        c = cache.get(ref)
        if c and c[2] >= perime:
            continue
        if time.time() > limite:
            break
        rid = ref[1:] if ref[0] == 'r' else eds.get(ref)
        if ref[0] == 'm' and rid is None:
            j = M.api(f'/masters/{ref[1:]}/versions', format='Vinyl', per_page=100) or {}
            vs = j.get('versions') or []
            best = max(vs, key=lambda v: ((v.get('stats') or {}).get('community') or {}).get('in_collection') or 0, default=None)
            rid = eds[ref] = str(best['id']) if best else ''
        if not rid:
            cache[ref] = [0, '', auj.toordinal()]
            continue
        j = M.api(f'/marketplace/price_suggestions/{rid}')
        if j is None:   # Discogs refuse : réglages de vendeur pas remplis
            vides += 1
            if vides >= 3 and not faits:
                M.log('Prix Discogs : refusés (réglages de vendeur à remplir sur Discogs)')
                return 'refus'
            continue
        v = (j or {}).get(ETAT_PRIX) or {}
        cache[ref] = [round(float(v.get('value') or 0), 2), v.get('currency', ''), auj.toordinal()]
        faits += 1
    return 'ok'


# ---------------------------------------------------------------- « Je veux » un titre : les vinyles qui le contiennent
_VERS_TI = re.compile(r'\b(remix|rmx|mix|mixed|edit|version|extended|original|radio|club|dub|rework|remaster(ed)?|\d{4})\b', re.I)


def _titre_nu(t):
    """Le titre sans sa version : « (Radio Edit) », « - Extended Mix », « (Original Mix) », « (X Remix) »… tombent."""
    t = re.sub(r'\s*[\(\[][^\)\]]*[\)\]]', '', t or '').strip()
    t = t.replace('\u00a0', ' ')
    while True:
        m = re.match(r'^(.*\S)\s+[-–—‐]\s+(.+)$', t)
        if not (m and _VERS_TI.search(m.group(2))):
            break
        t = m.group(1)
    return t.strip()


_VERS_AFF = re.compile(r'^((radio|single|album|club|original|extended|short|long|clean|explicit)?\s*(edit|version|mix|mixed|cut)?|radio edit|extended|original|mixed|remaster(ed)?( \d{4})?|\d{4} remaster(ed)?)$', re.I)


def titre_affiche(t):
    """Pour l'affichage : sans « (Radio Edit) », « - Extended Mix »… mais un remix reste."""
    def version(d):
        d = re.sub(r'\s+', ' ', re.sub(r'[-_‐–]', ' ', d)).strip()
        return bool(d) and not re.search(r'remix|rmx', d, re.I) and bool(_VERS_AFF.match(d))
    x = re.sub(r'\s*[\(\[]([^\)\]]*)[\)\]]', lambda m: '' if version(m.group(1)) else m.group(0), (t or '').replace('\u00a0', ' '))
    while True:   # « All I Got - Extended Mix - Mixed »
        m = re.match(r'^(.*\S)\s+[-–—‐]\s+(.+)$', x)
        if not (m and version(m.group(2))):
            break
        x = m.group(1)
    return x.strip() or (t or '')


def _meme(M, x, y):
    """Même morceau, quelle que soit la version (radio edit, extended, original mix, remix…)."""
    x, y = _titre_nu(x) or x, _titre_nu(y) or y
    return M.core2(M.titre_base(x) or x) == M.core2(M.titre_base(y) or y)


def vinyles_du_titre(M, artiste, titre, max_compils=20):
    """Albums vinyles de l'artiste puis compilations / BO qui contiennent ce titre (Discogs, recherche par morceau)."""
    tb = _titre_nu(titre) or titre   # « Get Lucky (Radio Edit) », « Down Below - Extended Mix » -> le titre seul
    na = M.norm(artiste)
    out, vus = [], set()

    def format_ok(r):
        # que des albums et des compilations : pas de single, maxi ou EP (2 ou 3 titres)
        # un EP passe s'il a plus de 4 titres (vérifié sur sa liste de titres)
        f = {x.lower() for x in (r.get('format') or [])}
        if f & {'single', 'maxi-single', '7"'}:
            return False
        if f & {'ep', 'mini-album'}:
            return 'ep'
        return bool(f & {'lp', 'album', 'compilation', '2xlp', '3xlp', '4xlp'}) or not f

    def nb_pistes(d):
        return len([p for p in d.get('tracklist') or [] if (p.get('type_') or 'track') == 'track'])

    def ajoute(r, compil):
        ref = f"m{r['master_id']}" if r.get('master_id') else f"r{r['id']}"
        fo = format_ok(r)
        if ref in vus or not fo:
            return
        if fo == 'ep' and not compil:   # pour une compilation, la liste est déjà vérifiée plus bas
            d = M.api(f"/masters/{r['master_id']}" if r.get('master_id') and r.get('type') == 'master' else f"/releases/{r['id']}") or {}
            if nb_pistes(d) <= 4:
                return
        ta, _, tt = (r.get('title') or '').partition(' - ')
        if not tt:
            return
        vus.add(ref)
        out.append({'ref': ref, 't': M.titre_propre(tt), 'a': M.nom_propre(ta), 'y': str(r.get('year') or ''),
                    'th': r.get('cover_image') or r.get('thumb') or '', 'have': int(((r.get('community') or {}).get('have')) or 0), 'c': compil})

    # 1) albums de l'artiste qui contiennent le titre
    for r in (M.api('/database/search', artist=artiste, track=tb, format='Vinyl', type='master', per_page=25) or {}).get('results') or []:
        ta = (r.get('title') or '').partition(' - ')[0]
        if M.norm(M.nom_propre(ta)) == na:
            ajoute(r, 0)
    # 2) compilations et bandes originales : on vérifie dans le détail que c'est bien ce titre, par cet artiste
    essais = 0
    for r in (M.api('/database/search', track=tb, format='Vinyl', type='release', per_page=50) or {}).get('results') or []:
        ta = M.norm(M.nom_propre((r.get('title') or '').partition(' - ')[0]))
        if ta == na:
            ajoute(r, 0)
            continue
        ref = f"m{r['master_id']}" if r.get('master_id') else f"r{r['id']}"
        if ref in vus or essais >= 12 or sum(1 for x in out if x['c']) >= max_compils:
            continue
        if not format_ok(r):
            continue
        essais += 1
        d = M.api(f"/releases/{r['id']}") or {}
        ok = nb_pistes(d) >= (5 if format_ok(r) == 'ep' else 6) and any(_meme(M, p.get('title', ''), tb) and any(M.norm(M.nom_propre(x.get('name', ''))) == na for x in (p.get('artists') or d.get('artists') or []))
                 for p in d.get('tracklist') or [])
        if ok:
            ajoute(r, 1)
    out.sort(key=lambda x: (x['c'], -x['have']))
    return out


def id_artiste(M, nom):
    """Identifiant Discogs d'un artiste d'après son nom (le premier résultat au nom exact), '' sinon."""
    try:
        for r in (M.api('/database/search', q=nom, type='artist', per_page=10) or {}).get('results') or []:
            if M.norm(re.sub(r'\s*\(\d+\)$', '', r.get('title') or '')) == M.norm(nom):
                return str(r['id'])
    except M.Epuise:
        raise
    except Exception:
        pass
    return ''


def chercher_titres(M, etat, demandes, possedes_refs, auj, limite):
    """Pour chaque titre voulu : recherche à l'ajout, puis toutes les semaines. Note les nouveaux vinyles trouvés."""
    cache = etat.setdefault('titres_res', {})
    notifs = []
    for tid, d in demandes.items():
        c = cache.get(tid)
        if c and 'aid' not in c and time.time() <= limite:   # l'artiste sur Discogs : pour ses albums et le favori depuis la fiche
            c['aid'] = id_artiste(M, d['a'])
        if c and c['le'] > auj.toordinal() - 7 and c.get('v') == 4:   # v4 : toutes versions du titre ; albums, compilations, EP de plus de 4 titres
            continue
        if time.time() > limite:
            break
        res = vinyles_du_titre(M, d['a'], d['t'])
        anciens = set(c['vus']) if c else None
        if anciens is not None:
            for x in res:
                if x['ref'] not in anciens and x['ref'] not in possedes_refs:
                    notifs.append({'id': tid, 'a': d['a'], 't': titre_affiche(d['t']), 'al': x['t'], 'ala': x['a'], 'le': auj.isoformat()})
        cache[tid] = {'v': 4, 'le': auj.toordinal(), 'res': res, 'aid': (c or {}).get('aid') or id_artiste(M, d['a']), 'vus': sorted({x['ref'] for x in res} | (anciens or set())),
                      'nv': sorted({x['ref'] for x in res} - (anciens or {x['ref'] for x in res}))}
    for tid in list(cache):
        if tid not in demandes:
            del cache[tid]
    etat['titres_notif'] = [n for n in etat.get('titres_notif', []) if n['le'] >= (auj - dt.timedelta(days=7)).isoformat()] + notifs
    return notifs
