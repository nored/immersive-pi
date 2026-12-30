"""German for everything the games write on the walls.

The games speak English; this turns their lines into German just before they
are sent to the projectors. Names that guests have typed stay untouched.
"""
from functools import lru_cache
import re

DRIVERS = {'SHEPHERD': ('DER', 'SCHÄFER'), 'BEEKEEPER': ('DER', 'IMKER'), 'SHEEP': ('DIE', 'SCHNUCKE'), 'WOLF': ('DER', 'WOLF')}
CUPS = {'HEATHER CUP': 'HEIDEPOKAL', 'SHEPHERD CUP': 'SCHÄFERPOKAL', 'SUMMIT CUP': 'GIPFELPOKAL', 'FULL CUP': 'GESAMTPOKAL'}
COURSES = {'HEATHER FARM': 'HEIDEHOF', 'SHEEP MEADOW': 'SCHAFWEIDE', 'PIETZMOOR': 'PIETZMOOR', 'GOLDEN BIRCHES': 'GOLDBIRKEN',
           'TOTENGRUND': 'TOTENGRUND', 'POTATO FIELDS': 'KARTOFFELACKER', 'BEE GARDEN': 'BIENENGARTEN', 'PINE FOREST': 'KIEFERNWALD',
           'SAND DUNES': 'SANDDÜNEN', 'WINTER HEATH': 'WINTERHEIDE', 'WILSEDER BERG': 'WILSEDER BERG'}
HITS = {'POTATO': 'KARTOFFEL', 'SHEEP SH@#!T': 'HEIDSCHNUCKENKÖTEL', 'HAY BALE': 'HEUBALLEN', 'BOULDER': 'FELSBROCKEN', 'LOG': 'BAUMSTAMM',
        'SNOWBALL': 'SCHNEEBALL', 'TRACTOR': 'TRAKTOR'}
LINES = {
    **CUPS, **COURSES, **HITS,
    # Heide Kart
    'HEIDE KART': 'HEIDE KART',
    'PRESS A TO DRIVE': 'A DRÜCKEN UND MITFAHREN',
    'PRESS A TO DRIVE HERE': 'A DRÜCKEN UND HIER FAHREN',
    'STICK PICKS THE CUP   A STARTS   Y CHANGES THE WALL': 'STICK  POKAL WÄHLEN   A  STARTEN   Y  WAND WECHSELN',
    'A  GAS     B  BRAKE     STICK  STEER': 'A  GAS     B  BREMSE     STICK  LENKEN',
    'RT  THROW     RB  DRIFT': 'RT  WERFEN     RB  DRIFTEN',
    'A  GAS     B  BRAKE     RT  THROW': 'A  GAS     B  BREMSE     RT  WERFEN',
    'HOLD A   GAS': 'A HALTEN   GAS GEBEN',
    'RT IS AT THE BACK ON THE RIGHT': 'RT IST HINTEN RECHTS AM CONTROLLER',
    'HOLD THE DRIFT IN A BEND FOR A BOOST': 'IN DER KURVE LANGE DRIFTEN GIBT SCHUB',
    'RB IN THE AIR   STUNT AND BOOST': 'RB IN DER LUFT   STUNT UND SCHUB',
    'WATCH OUT FOR THE TRACTOR': 'ACHTUNG TRAKTOR',
    'BIG FLOCKS ARE CROSSING': 'GROSSE HERDEN KREUZEN',
    'JUMP THE WATER   STAY OUT OF THE PUDDLES': 'SPRING ÜBERS WASSER   MEIDE DIE PFÜTZEN',
    'WHIRLWINDS THROW YOU INTO THE AIR': 'WIRBELWINDE WERFEN DICH IN DIE LUFT',
    'THREE JUMPS   ROLLING BOULDERS': 'DREI SPRÜNGE   ROLLENDE FELSBROCKEN',
    'TRACTORS AND ROLLING HAY BALES': 'TRAKTOREN UND ROLLENDE HEUBALLEN',
    'BEES MAKE YOU WOBBLE': 'BIENEN BRINGEN DICH INS SCHLINGERN',
    'LOGS ROLL ACROSS THE COURSE': 'BAUMSTÄMME ROLLEN ÜBER DIE STRECKE',
    'SANDSTORMS PUSH YOU SIDEWAYS': 'SANDSTÜRME DRÜCKEN DICH ZUR SEITE',
    'SLIPPERY ICE   GIANT SNOWBALLS': 'GLATTEIS   RIESIGE SCHNEEBÄLLE',
    'THE FINAL   EVERYTHING AT ONCE': 'DAS FINALE   ALLES AUF EINMAL',
    'GO': 'LOS',
    'WRONG WAY': 'FALSCHE RICHTUNG',
    'LAST LAP': 'LETZTE RUNDE',
    'PRESS RT   THROW THE POTATO': 'RT DRÜCKEN   KARTOFFEL WERFEN',
    'PRESS RT   HONEY BOOST': 'RT DRÜCKEN   HONIGSCHUB',
    'PRESS RT   DROP IT BEHIND YOU': 'RT DRÜCKEN   HINTER DIR ABLEGEN',
    'DRIVE THROUGH A BOX TO GET A WEAPON': 'FAHR DURCH EINE KISTE UND HOL DIR EINE WAFFE',
    '> > SANDSTORM > >': '> > SANDSTURM > >',
    '< < SANDSTORM < <': '< < SANDSTURM < <',
    'SPLASH': 'PLATSCH',
    'STUNT': 'STUNT',
    'BACK ON TRACK': 'ZURÜCK AUF DER STRECKE',
    'BEES': 'BIENEN',
    'WHIRLWIND': 'WIRBELWIND',
    'BAAA': 'MÄÄÄH',
    'FASTEST LAPS EVER': 'DIE SCHNELLSTEN RUNDEN',
    'MOST POINTS EVER': 'DIE MEISTEN PUNKTE',
    'NOBODY YET   BE THE FIRST': 'NOCH LEER   HOL DIR PLATZ 1',
    'THANK YOU FOR DRIVING': 'DANKE FÜRS MITFAHREN',
    'SAVED': 'GESPEICHERT',
    'YOUR NAME': 'DEIN NAME',
    'FINISHED': 'FERTIG',
    'SPACE': 'LEER',
    'UP DOWN LETTER   A TAKE   START FINISH': 'HOCH RUNTER  BUCHSTABE   A  NEHMEN   START  FERTIG',
    'A   DRIVE AGAIN': 'A   NOCH EINMAL FAHREN',
    # Star Crew
    'STAR CREW': 'STAR CREW',
    'BEST OF ALL TIME': 'EWIGE BESTENLISTE',
    'NO CREW YET   BE THE FIRST': 'NOCH KEINE CREW   SEID DIE ERSTEN',
    'SHIP LOST': 'SCHIFF VERLOREN',
    'NEW HIGH SCORE': 'NEUER REKORD',
    'WELL FLOWN': 'GUT GEFLOGEN',
    'UP AND DOWN  LETTER': 'HOCH UND RUNTER  BUCHSTABE',
    'A  NEXT      LEFT  BACK': 'A  WEITER      LINKS  ZURÜCK',
    'START  FINISHED': 'START  FERTIG',
    'A  SAVE THIS NAME': 'A  NAMEN SPEICHERN',
    'PRESS A TO PLAY AGAIN': 'A DRÜCKEN UND NOCH EINMAL SPIELEN',
    'WARNING': 'ACHTUNG',
    'MONSTER AHEAD': 'MONSTER VORAUS',
    'SHOOT ITS EYE WHEN IT OPENS': 'SCHIESST AUF DAS AUGE WENN ES SICH ÖFFNET',
    'RINGS FIRE THE MAIN CANNON': 'RINGE LADEN DIE HAUPTKANONE',
    'MONSTER DEFEATED': 'MONSTER BESIEGT',
    'SWITCH ON A CONTROLLER': 'CONTROLLER EINSCHALTEN',
    'OR PRESS A TO PLAY': 'ODER A DRÜCKEN UND MITSPIELEN',
    'NEW CONTROLLER': 'NEUER CONTROLLER',
    'HOLD THE SMALL BUTTON ON TOP': 'KLEINEN KNOPF OBEN GEDRÜCKT HALTEN',
    'LEFT STICK  FLY THROUGH THE RINGS': 'LINKER STICK  DURCH DIE RINGE FLIEGEN',
    'RIGHT STICK  AIM': 'RECHTER STICK  ZIELEN',
    'A  SHOOT': 'A  SCHIESSEN',
    'PILOT  FLY THROUGH THE RINGS': 'PILOT  DURCH DIE RINGE FLIEGEN',
    'GUNNERS  SHOOT THE WAY CLEAR': 'SCHÜTZEN  DEN WEG FREI SCHIESSEN',
    'Y  HAND OVER THE HELM': 'Y  STEUER ÜBERGEBEN',
    'VIEW  ADD PLAYERS': 'VIEW  WEITERE SPIELER',
    'RING MISSED': 'RING VERPASST',
    'MAIN CANNON  HIT': 'HAUPTKANONE  TREFFER',
    # Pairing a controller
    'BLUETOOTH IS NOT WORKING': 'BLUETOOTH GEHT NICHT',
    'CONTROLLER FOUND   CONNECTING': 'CONTROLLER GEFUNDEN   VERBINDE',
    'THAT DID NOT WORK   HOLD THE BUTTON AGAIN': 'NICHT GEKLAPPT   KNOPF NOCH EINMAL HALTEN',
    'SEARCHING FOR CONTROLLERS': 'SUCHE CONTROLLER',
    '1  PRESS THE XBOX BUTTON': '1  XBOX TASTE DRÜCKEN',
    '2  HOLD THE SMALL BUTTON ON TOP': '2  KLEINEN KNOPF OBEN GEDRÜCKT HALTEN',
    '   UNTIL THE LOGO FLASHES FAST': '   BIS DAS LOGO SCHNELL BLINKT',
}


def _any(words):
    return '(' + '|'.join(map(re.escape, words)) + ')'


WHO, CUP, PLACE = _any(DRIVERS), _any(CUPS), r'(\d)(?:ST|ND|RD|TH)'
AT = _any({**CUPS, **COURSES})
RULES = [(re.compile(pattern), change) for pattern, change in (
    (f'YOU ARE THE {WHO}', lambda m: 'DU BIST ' + ' '.join(DRIVERS[m[1]])),
    (f'< {CUP} >', lambda m: f'< {CUPS[m[1]]} >'),
    (r'(\d+) RACES', lambda m: f'{m[1]} RENNEN'),
    (r'ALL (\d+) COURSES', lambda m: f'ALLE {m[1]} STRECKEN'),
    (r'START IN (\d+)', lambda m: m[0]),
    (rf'{CUP}   RACE (\d+) OF (\d+)', lambda m: f'{CUPS[m[1]]}   RENNEN {m[2]} VON {m[3]}'),
    (r'BEST LAP EVER (\S+) (.*)', lambda m: f'REKORDRUNDE {m[1]} {m[2]}'),
    (rf'{PLACE}   FINISHED', lambda m: f'PLATZ {m[1]}   IM ZIEL'),
    (PLACE, lambda m: f'PLATZ {m[1]}'),
    (rf'(\d) {WHO} +(\S+) +(\d+)', lambda m: f'{m[1]} {DRIVERS[m[2]][1]:<9} {m[3]:>7} {m[4]:>5}'),
    (r'AFTER (\d+) OF (\d+) RACES', lambda m: f'NACH {m[1]} VON {m[2]} RENNEN'),
    (rf'([> ])(\d) {WHO} +(\d+) POINTS', lambda m: f'{m[1]}{m[2]} {DRIVERS[m[3]][1]:<9} {m[4]:>3} PUNKTE'),
    (f'NEXT   {_any(COURSES)}', lambda m: f'ALS NÄCHSTES   {COURSES[m[1]]}'),
    (f'{WHO} WINS THE {CUP}', lambda m: f'{" ".join(DRIVERS[m[1]])} GEWINNT DEN {CUPS[m[2]]}'),
    (rf'(?:YOU ARE )?{PLACE}   (\d+) CUP POINTS', lambda m: f'PLATZ {m[1]}   {m[2]} POKALPUNKTE'),
    (r'(\d+) POINTS   PLACE (\d+) EVER', lambda m: f'{m[1]} PUNKTE   PLATZ {m[2]} DER BESTENLISTE'),
    (r'(\d+) POINTS', lambda m: f'{m[1]} PUNKTE'),
    (rf'{AT} (\S+)   PLACE (\d+) EVER', lambda m: f'{LINES[m[1]]} {m[2]}   PLATZ {m[3]} DER BESTENLISTE'),
    (r'LAP RECORD (\S+)', lambda m: f'REKORDRUNDE {m[1]}'),
    (r'LAP (\S+)', lambda m: f'RUNDE {m[1]}'),
    (f'{_any(HITS)} FROM {WHO}', lambda m: f'{HITS[m[1]]} {"VON DER" if DRIVERS[m[2]][0] == "DIE" else "VOM"} {DRIVERS[m[2]][1]}'),
    (f'YOU HIT {WHO}', lambda m: f'{DRIVERS[m[1]][1]} GETROFFEN'),
    (r'(\S+) DRIVER( +\S+)', lambda m: f'{m[1]} FAHRER{m[2]}'),           # saved without typing a name
    (r'SCORE (\d+)', lambda m: f'PUNKTE {m[1]}'),
    (r'PILOT  (\d+)', lambda m: m[0]),
    (r'GUNNER  (\d+)', lambda m: f'SCHÜTZE  {m[1]}'),
    (r'(\d+)   PLACE (\d+) OF ALL TIME', lambda m: f'{m[1]}   PLATZ {m[2]} DER BESTENLISTE'),
    (r'SECTOR (\d+)', lambda m: f'SEKTOR {m[1]}'),
    (r'RING  (\d+)', lambda m: m[0]),
    (r'(\d+) CONTROLLERS? READY   PRESS A', lambda m: f'{m[1]} CONTROLLER BEREIT   A DRÜCKEN'),
)]


@lru_cache(4096)
def german(text):
    if text in LINES:
        return LINES[text]
    for pattern, change in RULES:
        found = pattern.fullmatch(text)
        if found:
            return change(found)
    return text                                          # numbers, single letters and the lists' own names
