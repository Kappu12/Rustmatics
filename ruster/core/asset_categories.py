"""Broad Rust asset categories shared by SQL filtering and the Add menu."""
import re


GROUPS = (
    ('MONUMENTS', 'Monuments', ('%/monument/%', '%/monuments/%', '%/radtown/%')),
    ('NATURE', 'Nature & Rocks', ('%/nature/%', '%/autospawn/%', '%/vegetation/%', '%/trees/%', '%/rocks/%', '%/cliffs/%')),
    ('BUILDING', 'Building & Modular', ('%/building/%', '%/building core/%', '%/construction/%', '%/buildings/%', '%/building parts/%')),
    ('INDUSTRIAL', 'Industrial', ('%/industrial/%', '%/pipes/%', '%/machinery/%', '%/electrical/%')),
    ('ROADS', 'Roads & Rail', ('%/roads/%', '%/road/%', '%/railway/%', '%/rail/%', '%/train%')),
    ('DEPLOYABLES', 'Deployables', ('%/deployable/%', '%/deployables/%')),
    ('FURNITURE', 'Furniture & Interior', ('%/furniture/%', '%/interior/%', '%/chairs/%', '%/tables/%')),
    ('PROPS', 'Props & Decoration', ('%/decor/%', '%/props/%', '%/decoration/%')),
    ('GAMEPLAY', 'Gameplay', ('%/spawners/%', '%/npc/%')),
    ('VEHICLES', 'Vehicles', ('%/vehicles/%', '%/vehicle/%', '%/boats/%')),
    ('EFFECTS', 'Effects & Lighting', ('%/effects/%', '%/fx/%', '%/lights/%', '%/lighting/%')),
    ('OTHER', 'Other Rust Prefabs', ()),
    ('DEVELOPMENT', 'Development & Primitives', ('%/modding/%',)),
    ('HIDDEN', 'Hidden & IO Helpers', ('%/tools/%', '%/engine/%', '%/player/%',
        '%/sound/%', '%/sounds/%', '%/sfx/%', '%/effects/%', '%/fx/%',
        '%/trigger/%', '%/triggers/%', '%/volumes/%', '%/test/%', '%/tests/%',
        '%/testing/%', '%/testscenario%', '%hidden%')),
    ('ALL_ASSETS', 'All Rust Assets (Including Hidden)', ()),
    # Append so saved Blender enum numbers retain their existing meaning.
    ('VOLUMES', 'Volumes', ('%/volumes_and_triggers/%', '%/volumes/%', '%/volume/%',
        '%/triggers/%', '%/trigger/%', '%/environmentvolume%.prefab',
        '%/modding/radiation/%', '%/structures/radiation/%', '%/generators/twotierradiation%.prefab',
        '%/monument/radiation/%', '%/launchsite/radiation.prefab',
        '%/safezone%.prefab', '%/prevent_building%.prefab',
        '%/prevent_movement%.prefab', '%/prevent_movment%.prefab',
        '%/dynamicpreventbuilding.prefab', '%/ioentitypreventbuilding.prefab',
        '%/npcpreventbuildingvolume.prefab', '%/terrain triggers.prefab')),
)
LABELS = {key: label for key, label, _ in GROUPS}


def _compile_patterns(patterns):
    # SQLite LIKE ignores ASCII case. A leading/trailing % is implicit
    # in search(), while an internal % must match arbitrary characters.
    def expression(pattern):
        start = '' if pattern.startswith('%') else '^'
        end = '' if pattern.endswith('%') else r'\Z'
        return start + re.escape(pattern.strip('%')).replace('%', '.*') + end

    return re.compile('|'.join(map(expression, patterns)), re.DOTALL)


# Volumes in monument/development directories take precedence. Hidden
# assets also belong to a primary group, so keep that filter separate.
_RULES = {key: _compile_patterns(patterns)
          for key, _label, patterns in sorted(GROUPS, key=lambda group: group[0] != 'VOLUMES')
          if patterns and key != 'HIDDEN'}


def is_volume(path):
    """Use the same bounded path rules as the browser, never every collider."""
    return bool(_RULES['VOLUMES'].search(path.lower()))


def category_for_path(path):
    """One deterministic SQLite callback instead of dozens of LIKE tests per row."""
    path = path.lower()
    for key, pattern in _RULES.items():
        if pattern.search(path):
            return key
    return 'OTHER'
