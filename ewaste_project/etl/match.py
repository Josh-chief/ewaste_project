"""Match breakdown rows (device-type counts) to delivery rows within each fiscal year."""
import json, re, itertools, difflib, collections

STOP = {'the','of','for','and','a','an','in','at','limited','ltd'}
ALIAS_TOK = {'authorithy':'authority','authorty':'authority','separtment':'department','vacational':'vocational','vacotional':'vocational','techanical':'technical',
             'secretariet':'secretariat','instute':'institute','concil':'council','develpoment':'development','kuccps':'kuccps','kentrade':'kenya trade network agency',
             'ken':'kenya','kengen':'kenya electricity generating company kengen','ict':'ict','icta':'ict authority','ksg':'kenya school of government','kebs':'kenya bureau of standards',
             'kephis':'kenya plant health inspectorate service','mck':'media council of kenya','tsc':'teachers service commission','ira':'insurance regulatory authority',
             'rba':'retirement benefits authority','nsdcc':'national syndemic diseases control council','tarda':'tana and athi rivers development authority','ufaa':'unclaimed financial assets authority',
             'tra':'tourism regulatory authority','nca':'national construction authority','kja':'kenya judiciary academy','ncia':'nairobi centre for international arbitration'}

def toks(name):
    s = name.lower().replace('&', ' and ')
    s = re.sub(r'[\(\)\-/,\.\']', ' ', s)
    s = re.sub(r'\b(\d+)(st|nd|rd|th)\b', '', s)
    out = []
    for t in s.split():
        t = ALIAS_TOK.get(t, t)
        out += t.split()
    return [t for t in out if t not in STOP]

def score(a, b):
    ta, tb = toks(a), toks(b)
    if not ta or not tb: return 0.0
    sa, sb = set(ta), set(tb)
    jac = len(sa & sb) / len(sa | sb)
    cont = len(sa & sb) / min(len(sa), len(sb))
    seq = difflib.SequenceMatcher(None, ' '.join(ta), ' '.join(tb)).ratio()
    return max(seq, jac, 0.9 * cont)

# (fy, breakdown sheet, breakdown row) -> (regex of delivery org name, delivery qty, reason)
OVERRIDES = {
 ('2022-23', 'device summary 22-23', 92): (r'keroka', 148, 'name differs (Keroka Technical Training Institute vs Keroka TTI)'),
 ('2023-24', 'device summary 23-24', 8): (r'interior', 289, "breakdown sheet labels this row 'Ministry Of Energy' but 289 = Interior and National Administration in the delivery list"),
 ('2024-25', 'collection Details FY24-25', 57): (r'ntsa', 542, 'name differs (NTSA vs National Transport & Safety Authority)'),
 ('2025-26', 'DEVICE COLLECTION DETAILS FY 25', 41): (r'^kebs$', 49, 'matched on quantity: breakdown sheet says KUCCPS=49 but delivery list says KEBS=49 (names look swapped)'),
 ('2025-26', 'DEVICE COLLECTION DETAILS FY 25', 43): (r'^kuccps', 141, 'matched on quantity: breakdown sheet says KEBS=141 but delivery list says KUCCPS=141 (names look swapped)'),
}

def match_fy(fy, dels, bds):
    """dels: list of delivery dicts (with idx); bds: list of breakdown dicts. Returns list of (bd, [deliveries], mode)."""
    free = {d['idx'] for d in dels}
    byidx = {d['idx']: d for d in dels}
    results = []
    unmatched_b = []
    TH = 0.5
    # pass 0: manual overrides (name in the breakdown sheet is wrong/different; the quantity identifies the delivery)
    rest = []
    for b in bds:
        ov = OVERRIDES.get((b['fy'], b['sheet'], b['row']))
        if ov:
            rx, q, why = ov
            c = [i for i in free if re.search(rx, byidx[i]['org_raw'], re.I) and byidx[i]['qty'] == q]
            if len(c) == 1:
                free.discard(c[0]); results.append((b, [byidx[c[0]]], 'manual: ' + why)); continue
        rest.append(b)
    bds = rest
    # pass 1: single delivery, name + exact qty (against TOTAL col then device sum)
    pend = []
    for b in bds:
        cands = []
        for i in free:
            d = byidx[i]; sc = score(b['org_raw'], d['org_raw'])
            q_ok = d['qty'] in (b['total_reported'], b['device_sum'])
            if q_ok and (sc >= TH or b['org_raw'] == '(unnamed row)'):
                cands.append((sc, -abs(d['row'] - b['row']), i))
        if cands:
            cands.sort(reverse=True)
            i = cands[0][2]; free.discard(i); results.append((b, [byidx[i]], 'exact'))
        else: pend.append(b)
    # pass 2: several deliveries of the same org whose quantities sum to the breakdown total
    pend2 = []
    for b in pend:
        near = [byidx[i] for i in free if score(b['org_raw'], byidx[i]['org_raw']) >= 0.6]
        found = None
        for n in range(2, min(len(near), 5) + 1):
            for combo in itertools.combinations(near, n):
                if sum(d['qty'] for d in combo) in (b['total_reported'], b['device_sum']): found = combo; break
            if found: break
        if found:
            for d in found: free.discard(d['idx'])
            results.append((b, list(found), 'sum-of-deliveries'))
        else: pend2.append(b)
    # pass 3: name-only; take the best-scoring free delivery and any other free deliveries of the same org
    for b in pend2:
        near = sorted(((score(b['org_raw'], byidx[i]['org_raw']), -abs(byidx[i]['row'] - b['row']), i) for i in free), reverse=True)
        near = [x for x in near if x[0] >= 0.6]
        if not near: unmatched_b.append(b); continue
        best = near[0]; chosen = [byidx[best[2]]]
        # if the best is a multi-delivery org and the sum is closer to the breakdown total, include siblings
        sib = [byidx[i] for sc, _, i in near[1:] if sc >= best[0] - 0.08 and score(byidx[best[2]]['org_raw'], byidx[i]['org_raw']) >= 0.85]
        tot_b = b['total_reported'] if b['total_reported'] is not None else b['device_sum']
        if sib and abs(sum(d['qty'] for d in chosen + sib) - tot_b) < abs(chosen[0]['qty'] - tot_b):
            chosen += sib
        for d in chosen: free.discard(d['idx'])
        results.append((b, chosen, 'name-only'))
    return results, unmatched_b, [byidx[i] for i in sorted(free)]

def run():
    dels = json.load(open('deliveries.json')); bds = json.load(open('breakdown.json'))
    for i, d in enumerate(dels): d['idx'] = i
    out = {}
    for fy in sorted({d['fy'] for d in dels}):
        res, ub, ud = match_fy(fy, [d for d in dels if d['fy'] == fy], [b for b in bds if b['fy'] == fy])
        out[fy] = (res, ub, ud)
    return dels, bds, out

if __name__ == '__main__':
    dels, bds, out = run()
    for fy, (res, ub, ud) in out.items():
        modes = collections.Counter(m for _, _, m in res)
        print('=' * 20, fy, dict(modes), 'unmatched breakdown:', len(ub), 'deliveries without breakdown:', len(ud))
        for b, ds, m in res:
            if m != 'exact':
                tb = b['total_reported'] if b['total_reported'] is not None else b['device_sum']
                print(f"  [{m}] BD r{b['row']} {b['org_raw'][:38]!r} total={tb} sumcells={b['device_sum']}  <->  " + ' + '.join(f"{d['org_raw'][:30]}({d['qty']})" for d in ds) + f" = {sum(d['qty'] for d in ds)}")
        for b in ub: print('  UNMATCHED BD', b['row'], b['org_raw'], b['total_reported'], b['device_sum'])
        for d in ud: print('  NO-BREAKDOWN', d['row'], d['category'], d['org_raw'][:50], d['qty'], d['date'])
