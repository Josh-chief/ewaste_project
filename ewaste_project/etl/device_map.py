"""Raw device header -> (canonical device type, device group). Ordered regex rules; first match wins.
The result is stored in the database (device_types + device_aliases) so it can be edited later without code changes."""
import re

RULES = [
 # ---- Computing
 (r'^(cpus?|cpu deck|desktop computers?|desktop|system units?|computer|all in one desktop|imac|workstation|computer casing)$', 'Desktop / CPU', 'Computers'),
 (r'^laptop$', 'Laptop', 'Computers'),
 (r'^(laptop (battery|batteries)|assorted laptop batteries)$', 'Laptop Battery', 'Computer Accessories'),
 (r'^laptop (charger|chargers|adapters?|adaptors?)$', 'Laptop Charger/Adapter', 'Computer Accessories'),
 (r'^laptop screens$', 'Laptop Screen', 'Computer Accessories'),
 (r'^(tablets?|apple ipdad air 2|ipads|apple products)$', 'Tablet / iPad / Apple', 'Computers'),
 (r'^thin client$', 'Thin Client', 'Computers'),
 (r'^(docking station|dock station)$', 'Docking Station', 'Computer Accessories'),
 (r'^motherboard$', 'Motherboard', 'Computer Accessories'),
 (r'^(maintenance kit|maintennace kit)$', 'Printer Maintenance Kit', 'Printing & Imaging'),
 (r'^keyboards?|keyboad$', 'Keyboard', 'Computer Accessories'),
 (r'^mouse$', 'Mouse', 'Computer Accessories'),
 (r'^(monitors?|vdu-screen)$', 'Monitor (LCD/LED)', 'Displays & TVs'),
 (r'^crt monitors$', 'Monitor (CRT)', 'Displays & TVs'),
 (r'^(wavetech screens|wavetec|ip screen|display|veto display|cisco display|view sonic display|vms display|cinematic display|smartboard)$', 'Display / Digital Signage', 'Displays & TVs'),
 (r'^(tv|tv frame|picture frame)$', 'TV', 'Displays & TVs'),
 (r'^(tv stands?|tv antenna)$', 'TV Stand / Antenna', 'Displays & TVs'),
 (r'^(tv decoder|decoder)$', 'TV Decoder', 'Displays & TVs'),
 # ---- Printing & imaging
 (r'^assorted printers/scanners/photocop(y|ies|iers)$', 'Assorted Printers / Scanners / Copiers', 'Printing & Imaging'),   # one mixed count; not split
 (r'^(printers?|drum printers|printer tray|wheel writers|afinia 3d|printer finisher|finisher)$', 'Printer', 'Printing & Imaging'),
 (r'^(etr printers|etr machine|receipt printers?|elec?ronic cash registers?)$', 'ETR / Thermal Printer', 'Printing & Imaging'),
 (r'^(photocopiers?|image runner)$', 'Photocopier', 'Printing & Imaging'),
 (r'^scanners?$', 'Scanner', 'Printing & Imaging'),
 (r'^(toners?|tonner/catridges|used tonners|tonners shocks|toner kits|cartridges|catridges|water toner)$', 'Toner / Cartridge', 'Printing & Imaging'),
 (r'^(ticket roll pcs|ticket rolls boxes|image film|teardrops|r0ll up banners|banners|media banners|roll up banners)$', 'Banners / Ticket Rolls / Media', 'Other'),
 # ---- Power
 (r'^ups$', 'UPS', 'Power'),
 (r'^ups batteries$', 'UPS Battery', 'Power'),
 (r'^(battery|batteries|dry cells/gaston batteries|battery chargers)$', 'Battery / Dry Cell', 'Power'),
 (r'^(solar panels?|solar chargers? controllers?)$', 'Solar Panel / Controller', 'Power'),
 (r'^(power supply|power supply unit|radio power supply|power unit|inverter|dc-ac inverter|power meter|handheld radio call chargers?|pdq chargers?|generator|voltage stabilizer|stabilizer|automatic voltage (switcher|regulator)|power edge|circuit breaker|75-amp)$', 'Power Supply / Regulator', 'Power'),
 (r'^(power cable|power strip|power sockets|sockets|extension cables?|exstension cables|ethernet cables|earth cable|vga &hdmi cables|assorted cables|cables rack|junction box)$', 'Cables & Power Strips', 'Cables & Accessories'),
 # ---- Networking
 (r'^(routers?|d-link|modem|gateway|media converter|nanostation)$', 'Router / Modem', 'Networking'),
 (r'^(switch|network switch|switch boards|hub|patch panel|servers/switches|routers/switches)$', 'Network Switch / Hub', 'Networking'),
 (r'^(wifi access points?|access points?)$', 'Wi-Fi Access Point', 'Networking'),
 (r'^(firewalls?|load balancers|internet devices|raw web|relate|satel(l)?ight terminals?)$', 'Firewall / Other Network Device', 'Networking'),
 # ---- Servers & storage
 (r'^(servers?|server rack|server rail|power edge)$', 'Server / Rack', 'Servers & Storage'),
 (r'^(hard disk|external hard disk|hard drive|hdd/sdd|disk raid|storage|compaq drive|tape readers.*|tape library|cd drive)$', 'Hard Disk / Storage', 'Servers & Storage'),
 (r'^(diskette|diskettes / dvds|cdw|cd-r|assorted video tapes|disco burner|floppy disk)$', 'Optical / Magnetic Media', 'Servers & Storage'),
 # ---- Telecom
 (r'^(telephone (sets|headsets|heads)|landline|exchange panasonic|ip phones?|iip phone|voip|pabx|telephone pabx|pbx machine|panasonic tor 200)$', 'Telephone / IP Phone', 'Telecom'),
 (r'^(fax machines?|fax modem)$', 'Fax Machine', 'Telecom'),
 (r'^mobile phones?$', 'Mobile Phone', 'Telecom'),
 (r'^(handheld radio calls?|radio call hf transreceivers?|winkink radios)$', 'Two-Way Radio', 'Telecom'),   # 'winkink' read as a radio type; see data_quality_log
 (r'^(headsets?|headphones)$', 'Headset', 'Telecom'),
 # ---- Audio / visual
 (r'^(projectors?|projector stand)$', 'Projector', 'Audio-Visual'),
 (r'^(remotes?)$', 'Remote Control', 'Audio-Visual'),
 (r'^(dvd( player)?|vcr|video cassette recorder|dvr)$', 'DVD / VCR Player', 'Audio-Visual'),
 (r'^(speakers?|computer speakers|sound system|sound mixer|sound receiver|amplifier|woofer|wireless receiver|mediacom air receiver)$', 'Speakers / Sound Equipment', 'Audio-Visual'),
 (r'^(microphones?|mouth pieces|digital conf system)$', 'Microphone / Conferencing', 'Audio-Visual'),
 (r'^(cctv camera|cameras?|digital camera|rf signal generator|video sync generator|digital time base corrector|colour corrector|universal counter|radio)$', 'Camera / CCTV / Broadcast', 'Audio-Visual'),
 (r'^(biometric (system|fingherprint unit)|biomertic handpunch|digital targets|digital gargets|electric guard|electric fence energi[sz]ers?|sensors|gps device)$', 'Biometric / Security / Sensor', 'Audio-Visual'),
 # ---- Office equipment
 (r'^(shredders?)$', 'Shredder', 'Office Equipment'),
 (r'^(typewriter|type writer)$', 'Typewriter', 'Office Equipment'),
 (r'^calculators?$', 'Calculator', 'Office Equipment'),
 (r'^(pdq machines?|card readers?|validators?)$', 'POS / Card Terminal', 'Office Equipment'),
 (r'^(money counter|cashcounter|multideck scales|weigh tronix indicator|digital weight machine)$', 'Money Counter / Scales', 'Office Equipment'),
 (r'^(binding machines?|binder|staplers|laminotor|animation machine|document processors|white boards)$', 'Binding / Stationery Machine', 'Office Equipment'),
 # ---- Appliances
 (r'^(microwave|cooker|blender|fridge|dispenser|water dispenser)$', 'Kitchen / Water Appliance', 'Appliances'),
 (r'^(air conditioners?|air conditioner|air conditioners/fans|fan|air fan|heaters?|air purifier|blower|dust blower|hand dr(y|i)er|shower heads)$', 'Fan / AC / Heater / Blower', 'Appliances'),
 (r'^(clock|wall clock)$', 'Clock', 'Appliances'),
 # ---- Other furniture / misc
 (r'^(cabinet|rock cabinet|drawer|frames|table cover|metallic white box|safe deposite box|door closer|tape measure|lamp stands|lampp|photographic lights)$', 'Furniture / Fixtures / Lamps', 'Other'),
 (r'^(assorted items|assorted electronic parts.*|e|epad|controller|control units|terminator)$', 'Assorted / Unspecified', 'Other'),
]
COMPILED = [(re.compile(p), c, g) for p, c, g in RULES]

def norm(h):
    return re.sub(r'\s+', ' ', str(h).strip().lower())

def map_header(h):
    n = norm(h)
    for rx, canon, grp in COMPILED:
        if rx.match(n): return canon, grp
    return 'Other / Unmapped', 'Other'

if __name__ == '__main__':
    import json, collections
    rows = json.load(open('breakdown.json'))
    tot = collections.Counter(); raws = collections.defaultdict(collections.Counter)
    for r in rows:
        for h, q in r['items']:
            c, g = map_header(h); tot[(g, c)] += q; raws[c][h.upper()] += q
    for (g, c), q in sorted(tot.items(), key=lambda x: (x[0][0], -x[1])): print(f'{g:22} {c:36} {q:6}  <- {dict(raws[c].most_common(6))}')
    print(len(tot), 'canonical types')
    print('UNMAPPED:', dict(raws['Other / Unmapped']))
