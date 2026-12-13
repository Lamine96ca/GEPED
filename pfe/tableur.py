"""
Exports Excel et CSV sans formule cachée dans les données (« injection de formule »).

Une valeur saisie par quelqu'un (adresse, nom du tuteur, thème…) qui commence par « = » deviendrait une FORMULE
dans le fichier Excel (openpyxl l'écrit comme telle), et une valeur qui commence par = + - @ est lue comme une
formule quand Excel ouvre un CSV. Une formule piégée peut ouvrir un lien, envoyer des données ou lancer une
commande sur le poste qui ouvre le fichier. Ces valeurs reçoivent donc une apostrophe devant : elles restent
lisibles, comme du texte.

- `texte_sur(v)`     : une valeur avant de l'écrire dans un classeur Excel ;
- `ligne_sure(l)`    : une ligne entière (classeurs « write_only », ws.append) ;
- `proteger_classeur(wb)` : juste avant wb.save, toutes les cellules d'un classeur ordinaire ;
- `cellule_csv(v)`   : une valeur avant de l'écrire dans un CSV (et `ligne_csv`).

Les formules voulues par GePed (fiche de notes : code de contrôle) sont écrites APRÈS la protection.
"""
import re

# Valeur qui n'est qu'un nombre ou un numéro de téléphone (+224 628 00 00 00, -3,5) : jamais modifiée
_NOMBRE = re.compile(r'^[+-]?[\d\s.,()/]+$')
_DEBUTS_CSV = ('=', '+', '-', '@', '\t', '\r')


def texte_sur(v):
    """Excel (.xlsx) : seule une valeur qui commence par « = » devient une formule."""
    if isinstance(v, str) and v.lstrip().startswith('='):
        return "'" + v
    return v


def ligne_sure(ligne):
    return [texte_sur(v) for v in ligne]


def proteger_classeur(wb):
    """Toute cellule devenue formule (valeur commençant par « = ») redevient du texte. Classeur ordinaire seulement."""
    for ws in wb.worksheets:
        for rangee in ws.iter_rows():
            for c in rangee:
                if c.data_type == 'f' and isinstance(c.value, str):
                    c.value = "'" + c.value
    return wb


def cellule_csv(v):
    if isinstance(v, str) and v.lstrip(' ')[:1] in _DEBUTS_CSV and not _NOMBRE.match(v.strip()):
        return "'" + v
    return v


def ligne_csv(ligne):
    return [cellule_csv(v) for v in ligne]
