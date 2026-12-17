"""Raw organization name -> (canonical organization, site/branch). Ordered; first regex match on the lower-cased name wins.
Stored in the database (organization_aliases) so new spellings can be added without code changes."""
import re

SD = 'State Department for '
RULES = [
 # --- Judiciary family (check before generic rules)
 (r'judiciary academy|\bkja\b', 'Kenya Judiciary Academy', None),
 (r'judiciary|magistrate', 'The Judiciary', lambda n: next((s for p, s in [('kerugoya','Kerugoya'),('gichugu','Gichugu'),('kisii','Kisii'),('nakuru','Nakuru'),('nanyuki','Nanyuki'),('nyamira','Nyamira')] if p in n), 'Headquarters')),
 # --- multi-site organizations
 (r'kenya plant health|kephis', 'Kenya Plant Health Inspectorate Service (KEPHIS)', lambda n: next((s for p, s in [('kitale','Kitale'),('naivasha','Naivasha'),('kisumu','Kisumu'),('nakuru','Nakuru'),('muguga','Muguga'),('nairobi','Nairobi'),('mombasa','Mombasa')] if p in n), None)),
 (r'ken ?gen', 'Kenya Electricity Generating Company (KenGen)', lambda n: next((s for p, s in [('olkaria','Olkaria'),('western','Western'),('mombasa','Mombasa'),('stima','Stima Plaza'),('upper tana','Upper Tana')] if p in n), None)),
 (r'^ict authority|^information and communications technology|icta', 'ICT Authority', lambda n: 'Kitui' if 'kitui' in n else ('Kibwezi' if ('kibwezi' in n or 'kiwezi' in n) else None)),
 (r'kenya bureau (of )?standards|^kebs', 'Kenya Bureau of Standards (KEBS)', lambda n: 'Mombasa' if 'mombasa' in n else None),
 (r'syndemic|aids control', 'National Syndemic Diseases Control Council (NSDCC, formerly NACC)', lambda n: 'Kisumu/Siaya' if 'kisumu' in n else ('Nairobi' if 'nairobi' in n else None)),
 (r'auditor general', 'Office of the Auditor General', lambda n: 'Nyeri' if 'nyeri' in n else None),
 (r'school of government|^ksg', 'Kenya School of Government (KSG)', lambda n: 'Matuga' if 'matuga' in n else None),
 # --- water agencies (distinct entities)
 (r'lake victoria south', 'Lake Victoria South Water Works Development Agency', None),
 (r'tana (river |water )?(water )?works|tana water development', 'Tana Water Works Development Agency', None),
 (r'tana and athi|tarda', 'Tana and Athi Rivers Development Authority (TARDA)', None),
 (r'athi water', 'Athi Water Works Development Agency', None),
 # --- regulators / authorities
 (r'tourism regulatory', 'Tourism Regulatory Authority (TRA)', None),
 (r'insurance regulatory|^ira\b', 'Insurance Regulatory Authority (IRA)', None),
 (r'communications authori', 'Communications Authority of Kenya', None),
 (r'competition authority', 'Competition Authority of Kenya', None),
 (r'national communications secretariat', 'National Communications Secretariat', None),
 (r'transport (and|&) safety|^ntsa', 'National Transport and Safety Authority (NTSA)', None),
 (r'biosafety', 'National Biosafety Authority', None),
 (r'wildlife service|\bkws\b', 'Kenya Wildlife Service (KWS)', None),
 (r'maritime authority', 'Kenya Maritime Authority (KMA)', None),
 (r'ports authority', 'Kenya Ports Authority (KPA)', None),
 (r'investment authority', 'Kenya Investment Authority', None),
 (r'retirement benefits', 'Retirement Benefits Authority (RBA)', None),
 (r'public procurement', 'Public Procurement Regulatory Authority', None),
 (r'sacco societies', 'Sacco Societies Regulatory Authority (SASRA)', None),
 (r'energy and petroleum', 'Energy and Petroleum Regulatory Authority (EPRA)', None),
 (r'water services regulatory', 'Water Services Regulatory Board', None),
 (r'anti.?counterfeit', 'Anti-Counterfeit Authority', None),
 (r'anti.?doping', 'Anti-Doping Agency of Kenya', None),
 (r'accreditation service', 'Kenya Accreditation Service', None),
 (r'national construction authority|^nca\b', 'National Construction Authority (NCA)', None),
 (r'national authority for the campaign', 'National Authority for the Campaign Against Alcohol and Drug Abuse (NACADA)', None),
 (r'policing oversight', 'Independent Policing Oversight Authority (IPOA)', None),
 (r'administrative justice', 'Commission on Administrative Justice', None),
 (r'gender and equality', 'National Gender and Equality Commission', None),
 (r'law reform', 'Kenya Law Reform Commission (KLRC)', None),
 (r'teachers? service commission|^tsc', 'Teachers Service Commission (TSC)', None),
 (r'unclaimed financial', 'Unclaimed Financial Assets Authority (UFAA)', None),
 (r'pest control', 'Pest Control Products Board', None),
 (r'dairy board', 'Kenya Dairy Board', None),
 (r'roads board', 'Kenya Roads Board', None),
 (r'national highway', 'Kenya National Highways Authority (KeNHA)', None),
 (r'tourist board|tourism board', 'Kenya Tourism Board', None),
 (r'tourism fund', 'Tourism Fund', None),
 (r'trade network|kentrade', 'Kenya Trade Network Agency (KenTrade)', None),
 (r'universities and colleges central|kuccps', 'Kenya Universities and Colleges Central Placement Service (KUCCPS)', None),
 (r'petroleum refineries', 'Kenya Petroleum Refineries Limited', None),
 (r'shipping line', 'Kenya National Shipping Line (KNSL)', None),
 (r'forestry research', 'Kenya Forestry Research Institute (KEFRI)', None),
 (r'agricultural and livestock research|kalro|agriculural', 'Kenya Agricultural and Livestock Research Organisation (KALRO)', None),
 (r'geothermal', 'Geothermal Development Company', None),
 (r'engineers board', 'Engineers Board of Kenya', None),
 (r'space agency', 'Kenya Space Agency', None),
 (r'medical research', 'Kenya Medical Research Institute (KEMRI)', None),
 (r'kenyatta national hospital', 'Kenyatta National Hospital', None),
 (r'institute of mass communication', 'Kenya Institute of Mass Communication (KIMC)', None),
 (r'special education', 'Kenya Institute of Special Education (KISE)', None),
 (r'education management', 'Kenya Education Management Institute (KEMI)', None),
 (r'industrial property', 'Kenya Industrial Property Institute (KIPI)', None),
 (r'industrial research', 'Kenya Industrial Research and Development Institute (KIRDI)', None),
 (r'public policy|policy research', 'Kenya Institute for Public Policy Research and Analysis (KIPPRA)', None),
 (r'kenya water institute', 'Kenya Water Institute', None),
 (r'animal genetic', 'Kenya Animal Genetic Resources Centre', None),
 (r'school of law', 'Kenya School of Law', None),
 (r'council for law reporting', 'National Council for Law Reporting', None),
 (r'council of legal education', 'Council of Legal Education', None),
 (r'capital market', 'Capital Markets Authority', None),
 (r'export processing', 'Export Processing Zones Authority', None),
 (r'housing corporation', 'National Housing Corporation', None),
 (r'drought management', 'National Drought Management Authority (NDMA)', None),
 (r'population and development', 'National Council for Population and Development', None),
 (r'persons? with disab', 'National Council for Persons with Disabilities', None),
 (r'crime research', 'National Crime Research Centre', None),
 (r'water harvesting', 'National Water Harvesting and Storage Authority', None),
 (r'huduma', 'Huduma Kenya Secretariat', None),
 (r'media council', 'Media Council of Kenya (MCK)', None),
 (r'rural electrification', 'Rural Electrification and Renewable Energy Corporation (REREC)', None),
 (r'agricultural finance', 'Agricultural Finance Corporation', None),
 (r'arids? and semi', 'Arid and Semi-Arid Lands (ASAL)', None),
 (r'commodities fund', 'Commodities Fund', None),
 (r'university fund', 'University Fund', None),
 (r'youth enterprise', 'Youth Enterprise Development Fund Board', None),
 (r'nairobi cent(re|er) for international arbitration', 'Nairobi Centre for International Arbitration (NCIA)', None),
 (r'policyholders', 'Policyholders Compensation Fund (PCF)', None),
 (r'president.?s award', "The President's Award", None),
 (r'school equipment', 'School Equipment Production Unit', None),
 (r'national treasury', 'The National Treasury', None),
 (r'ems kenya', 'EMS Kenya', None),
 (r'attorney general', 'Office of the Attorney General and Department of Justice', None),
 # --- TVET authority (appears under several categories)
 (r'technical and (vocational|vacational|vacotional) education|technical and vocational educational|techanical', 'Technical and Vocational Education and Training Authority (TVETA)', None),
 # --- ministries / state departments (note FY22-23 + wide sheets use a number of spellings)
 (r'deputy president', 'Office of the Deputy President', None),
 (r'ministry of youth affairs', 'Ministry of Youth Affairs, Creative Economy and Sports', None),
 (r'youth affairs', SD + 'Youth Affairs and Creative Economy', None),
 (r'ministry of energy|state department (of|for) energy', SD + 'Energy', None),
 (r'interior and national', SD + 'Interior and National Administration', None),
 (r'environment and climate', SD + 'Environment and Climate Change', None),
 (r'university education', SD + 'University Education', None),
 (r'gender, culture|gender.*heritage', SD + 'Gender, Culture, the Arts and Heritage', None),
 (r'east african community', SD + 'East African Community', None),
 (r'tourism and wildlife|state department (for|of) tourism', SD + 'Tourism', None),
 (r'state house', 'State House Nairobi', None),
 (r'blue economy', SD + 'Blue Economy and Fisheries', None),
 (r'economic planning|blue economic', SD + 'Economic Planning', None),
 (r'public service', SD + 'Public Service and Human Capital Development', None),
 (r'lands (&|and) physical', SD + 'Lands and Physical Planning', None),
 (r'correctional', SD + 'Correctional Services', None),
 (r'devolution', SD + 'Devolution', None),
 (r'labou?r', SD + 'Labour and Social Protection', None),
 (r'irrigation', SD + 'Irrigation', None),
 (r'public works', SD + 'Public Works', None),
 (r'state department of transport', SD + 'Transport', None),
 # --- universities, TVET, county, private
 (r'university of nairobi', 'University of Nairobi', None),
 (r'rongo', 'Rongo University', None), (r'moi university', 'Moi University', None), (r'bomet', 'Bomet University College', None),
 (r'kabianga', 'University of Kabianga', None), (r'pwani', 'Pwani University', None), (r'karatina', 'Karatina University', None),
 (r'garissa', 'Garissa University', None),
 (r'bondo', 'Bondo TTI', None), (r'wote', 'Wote TTI', None), (r'shamberere', 'Shamberere TTI', None), (r'thika tti', 'Thika TTI', None),
 (r'kisumu national polytechnic', 'Kisumu National Polytechnic', None), (r'kisii national polytechnic', 'Kisii National Polytechnic', None),
 (r'keroka', 'Keroka TTI', None), (r'bukura', 'Bukura Agricultural College', None), (r'migori', 'Migori Teachers College', None),
 (r'machakos (technical )?institute for the blind', 'Machakos Technical Institute for the Blind', None),
 (r'county assembly of bungoma', 'County Assembly of Bungoma', None),
 (r'agile business', 'Agile Business Technologies', None), (r'next technologies', 'Next Technologies Limited', None), (r'ryan?tel|ryatel', 'Ryatel Connecting Africa', None),
 (r'^ministry of mining', SD + 'Blue Economy and Fisheries', None),
]
COMPILED = [(re.compile(p), c, s) for p, c, s in RULES]

def canon_org(raw):
    n = re.sub(r'\s+', ' ', str(raw).lower()).strip()
    n = re.sub(r'^the ', '', n)
    for rx, canon, site in COMPILED:
        if rx.search(n):
            s = site(n) if callable(site) else site
            return canon, s
    return None, None

if __name__ == '__main__':
    import json, collections
    dels = json.load(open('deliveries.json')); bds = json.load(open('breakdown.json'))
    m = collections.defaultdict(set); miss = set()
    for r in dels + bds:
        c, s = canon_org(r['org_raw'])
        if c is None: miss.add(r['org_raw'])
        else: m[c].add(r['org_raw'] + (f'  [{s}]' if s else ''))
    print('UNMAPPED:', sorted(miss))
    print(len(m), 'canonical organizations')
    for c in sorted(m): print('-', c, '\n     ', ' || '.join(sorted(m[c]))[:400])
