"""Hacksaw: VFX recolouring for League of Legends BIN files.

The features follow Hacksaw by TheMartynasXS
(https://github.com/TheMartynasXS/Hacksaw). The recolour rules (which values
are colours, the random, gradient and HSL modes, probability tables, the
colour filter) are ported from Quartz by QUARTZ
(https://github.com/RitoShark/Quartz), see hacksaw_quartz_license.txt.

Everything works directly on pyRitoFile BIN objects, so nothing is converted to
text on the way in or out, and asset paths are read both as `string` and as
hashed `file` values.
"""
import copy
import json
import os
import random
import re
import shutil
from struct import Struct

from xxhash import xxh64

from . import hash_helper, lepath
from .pyRitoFile import bin_fast
from .pyRitoFile.bin import BIN, BINField, BINHasher, BINType
from .pyRitoFile.structs import Vector


def _name(value):
    return BINHasher.raw_to_hex(value)


VFX_SYSTEM = _name('VfxSystemDefinitionData')
STATIC_MATERIAL = _name('StaticMaterialDef')
EMITTER_LISTS = (
    _name('complexEmitterDefinitionData'),
    _name('simpleEmitterDefinitionData'),
)
PARTICLE_NAME = _name('particleName')
EMITTER_NAME = _name('emitterName')
BLEND_MODE = _name('blendMode')
DISABLED = _name('disabled')
CONSTANT_VALUE = _name('constantValue')
DYNAMICS = _name('dynamics')
VALUES = _name('values')
TIMES = _name('times')
PROBABILITY_TABLES = _name('probabilityTables')
KEY_VALUES = _name('keyValues')
KEY_TIMES = _name('keyTimes')
ANIMATED_COLOR = _name('VfxAnimatedColorVariableData')
REFLECTION = _name('reflectionDefinition')
LINGER = _name('linger')
PARAM_VALUES = _name('paramValues')
SAMPLER_VALUES = _name('samplerValues')
NAME = _name('name')
VALUE = _name('value')

# Colour slots, in the order the GUI shows them.
SLOTS = ('LC', 'OC', 'RC', 'BC', 'Color')
SLOT_NAMES = {
    'LC': 'Linger colour',
    'OC': 'Outline (fresnel) colour',
    'RC': 'Reflection fresnel colour',
    'BC': 'Birth colour',
    'Color': 'Main colour',
}
# Where each slot lives: (field name, containers that may hold it).
# None is the emitter itself.
_SLOT_FIELDS = {
    'LC': ((_name('lingerColor'), (None, LINGER)),
           (_name('SeparateLingerColor'), (None, LINGER))),
    'OC': ((_name('fresnelColor'), (None, REFLECTION)),
           (_name('outlineColor'), (None, REFLECTION))),
    'RC': ((_name('reflectionFresnelColor'), (None, REFLECTION)),),
    'BC': ((_name('birthColor'), (None,)),),
    'Color': ((_name('color'), (None,)),),
}

BLEND_MODE_NAMES = (
    'Additive (premultiplied)', 'Alpha', 'Darken', 'Opaque', 'Additive',
    'Premultiplied', 'Min', 'Max', 'Destination alpha',
)

MODES = (
    ('random', 'Random'),
    ('random_keyframe', 'Random gradient'),
    ('linear', 'Linear gradient'),
    ('wrap', 'Wrap'),
    ('override', 'Override gradient'),
    ('shift', 'HSL shift'),
    ('shift_hue', 'Set hue'),
    ('inverse', 'Inverse'),
)
PALETTE_MODES = ('random', 'random_keyframe', 'linear', 'wrap', 'override')

TEXTURE_EXTENSIONS = ('.tex', '.dds', '.png', '.jpg')
MESH_EXTENSIONS = ('.scb', '.sco', '.skn')
ASSET_EXTENSIONS = TEXTURE_EXTENSIONS + MESH_EXTENSIONS
_ASSET_LABELS = {
    _name('texture'): 'Texture',
    _name('particleColorTexture'): 'Colour texture',
    _name('erosionMapName'): 'Erosion map',
    _name('textureMult'): 'Mult texture',
    _name('paletteTexture'): 'Palette texture',
    _name('normalMap'): 'Normal map',
    _name('normalMapTexture'): 'Normal map',
    _name('texturePath'): 'Texture',
    _name('mSimpleMeshName'): 'Mesh',
    _name('mMeshName'): 'Mesh',
}

_F32 = Struct('<f')


def _f32(value):
    """The value as it will be read back from the file."""
    return _F32.unpack(_F32.pack(value))[0]


def clamp(value, low=0.0, high=1.0):
    return low if value < low else high if value > high else value


# ------------------------------------------------------------------- colour math

def is_black_or_white(rgba):
    r, g, b = rgba[0], rgba[1], rgba[2]
    return (r == 0.0 and g == 0.0 and b == 0.0) or (r == 1.0 and g == 1.0 and b == 1.0)


def to_hsl(rgba):
    r, g, b = rgba[0], rgba[1], rgba[2]
    high = max(r, g, b)
    low = min(r, g, b)
    delta = high - low
    lightness = (high + low) / 2.0
    if delta == 0.0:
        return 0.0, 0.0, lightness
    divisor = (2.0 - high - low) if lightness > 0.5 else (high + low)
    # HDR colours (above 1) can make the divisor zero.
    saturation = delta / divisor if divisor else 1.0
    if high == r:
        hue = ((g - b) / delta) % 6.0
    elif high == g:
        hue = (b - r) / delta + 2.0
    else:
        hue = (r - g) / delta + 4.0
    return hue / 6.0, saturation, lightness


def from_hsl(hue, saturation, lightness):
    if saturation == 0.0:
        return lightness, lightness, lightness
    if lightness < 0.5:
        q = lightness * (1.0 + saturation)
    else:
        q = lightness + saturation - lightness * saturation
    p = 2.0 * lightness - q

    def channel(t):
        t %= 1.0
        if t < 1.0 / 6.0:
            return p + (q - p) * 6.0 * t
        if t < 0.5:
            return q
        if t < 2.0 / 3.0:
            return p + (q - p) * (2.0 / 3.0 - t) * 6.0
        return p

    return channel(hue + 1.0 / 3.0), channel(hue), channel(hue - 1.0 / 3.0)


def hsl_shift(rgba, hue, saturation, lightness):
    """Hue in degrees, saturation and lightness in percent."""
    h, s, l = to_hsl(rgba)
    h = (h + hue / 360.0) % 1.0
    # A zero slider leaves that part of the colour exactly as it was.
    if saturation:
        s = clamp(s + saturation / 100.0, 0.01, 1.0)
    if lightness:
        l = clamp(l + lightness / 100.0, 0.01, 1.0)
    r, g, b = from_hsl(h, s, l)
    return r, g, b, rgba[3]


def sample_palette(palette, t):
    """palette is [((r, g, b, a), time)] sorted by time."""
    if not palette:
        return 0.5, 0.5, 0.5, 1.0
    if len(palette) == 1:
        return palette[0][0]
    t = clamp(t, palette[0][1], palette[-1][1])
    left, right = palette[0], palette[-1]
    for first, second in zip(palette, palette[1:]):
        if first[1] <= t <= second[1]:
            left, right = first, second
            break
    span = right[1] - left[1]
    weight = (t - left[1]) / span if span else 0.0
    return tuple(a + (b - a) * weight for a, b in zip(left[0], right[0]))


def matches_filter(rgba, targets, tolerance):
    """True when the colour is close to one of `targets` (tolerance 0..100)."""
    if not targets:
        return True
    for target in targets:
        distance = sum((a - b) ** 2 for a, b in zip(rgba[:3], target[:3])) ** 0.5
        if tolerance <= 0:
            # Same hue family, or practically the same colour.
            h1, s1, _ = to_hsl(rgba)
            h2, s2, _ = to_hsl(target)
            hue_distance = min(abs(h1 - h2), 1.0 - abs(h1 - h2))
            if (hue_distance < 0.08 and s1 > 0.1 and s2 > 0.1) or distance < 0.1:
                return True
        elif distance <= tolerance / 100.0 * 1.5:
            return True
    return False


class Settings:
    """What "Recolor" does."""

    def __init__(self, mode='random', palette=(), ignore_black_white=True,
                 hue=0.0, saturation=0.0, lightness=0.0, target_hue=0.0,
                 filter_colors=(), tolerance=30, seed=None):
        self.mode = mode
        self.palette = sorted(
            ((tuple(rgba), time) for rgba, time in palette), key=lambda stop: stop[1]
        )
        self.ignore_black_white = ignore_black_white
        self.hue = hue
        self.saturation = saturation
        self.lightness = lightness
        self.target_hue = target_hue
        self.filter_colors = list(filter_colors)
        self.tolerance = tolerance
        self.random = random.Random(seed)

    def keeps(self, rgba):
        """True for colours that must not be touched."""
        if self.ignore_black_white and is_black_or_white(rgba):
            return True
        return not matches_filter(rgba, self.filter_colors, self.tolerance)


# ------------------------------------------------------------------- BIN access

def _find(fields, name):
    if fields:
        for field in fields:
            if field.hash == name:
                return field
    return None


def _struct_fields(field):
    """Fields of a pointer or embed, else an empty list."""
    if field is not None and field.type in (BINType.POINTER, BINType.EMBED):
        return field.data or []
    return []


def _list_of(field, value_types):
    if (field is not None and field.type in (BINType.LIST, BINType.LIST2)
            and field.value_type in value_types):
        return field.data
    return None


def _as_rgba(value):
    w = value.w
    return value.x, value.y, value.z, 1.0 if w is None else w


class _VectorNode:
    """One vec3/vec4 colour: owner[key] when owner is a list, else owner.data."""

    def __init__(self, owner, key=None):
        self.owner = owner
        self.key = key

    def get(self):
        return _as_rgba(self.owner.data if self.key is None else self.owner[self.key])

    def set(self, rgba, history):
        old = self.owner.data if self.key is None else self.owner[self.key]
        x, y, z = _f32(rgba[0]), _f32(rgba[1]), _f32(rgba[2])
        w = None if old.w is None else _f32(rgba[3])
        if (old.x, old.y, old.z, old.w) == (x, y, z, w):
            return False
        new = Vector(x, y, z, w)
        if self.key is None:
            history.set_attribute(self.owner, 'data', new)
        else:
            history.set_item(self.owner, self.key, new)
        return True


class _TableNode:
    """One colour spread over the keyValues of up to four probability tables."""

    def __init__(self, channels):
        self.channels = channels    # [(list, index) or None] * 4

    def get(self):
        return tuple(
            1.0 if channel is None else channel[0][channel[1]]
            for channel in self.channels
        )

    def set(self, rgba, history):
        changed = False
        for channel, value in zip(self.channels, rgba):
            if channel is None:
                continue
            items, index = channel
            value = _f32(value)
            if items[index] != value:
                history.set_item(items, index, value)
                changed = True
        return changed


class Key:
    __slots__ = ('node', 'time', 'is_constant')

    def __init__(self, node, time, is_constant=False):
        self.node = node
        self.time = time
        self.is_constant = is_constant

    @property
    def rgba(self):
        return self.node.get()


class ColorProp:
    """One colour field: a plain vec3/vec4 or a ValueColor.

    The keys are read from the live BIN on every call, so they stay right after
    undo, redo and structural edits.
    """

    def __init__(self, field):
        self.field = field

    def parts(self):
        """(keys, storage): storage is 'constant', 'curve' or 'tables'.

        For curves and tables the ValueColor constant, when present, is the
        first key and is marked `is_constant`.
        """
        field = self.field
        if field.type in (BINType.VEC3, BINType.VEC4):
            return [Key(_VectorNode(field), 0.0, True)], 'constant'

        fields = _struct_fields(field)
        keys = []
        constant = _find(fields, CONSTANT_VALUE)
        if constant is not None and constant.type in (BINType.VEC3, BINType.VEC4):
            keys.append(Key(_VectorNode(constant), 0.0, True))

        owner = _struct_fields(_find(fields, DYNAMICS)) or fields

        # Probability tables win over `values`: when a table has keys, that is
        # where the colour lives and `values` is only a placeholder.
        table_keys = self._table_keys(_find(owner, PROBABILITY_TABLES))
        if table_keys:
            return keys + table_keys, 'tables'

        values = _find(owner, VALUES)
        items = _list_of(values, (BINType.VEC3, BINType.VEC4))
        if items:
            times = _list_of(_find(owner, TIMES), (BINType.F32,)) or []
            count = len(items)
            for index in range(count):
                if index < len(times):
                    time = times[index]
                else:
                    time = index / (count - 1) if count > 1 else 0.0
                keys.append(Key(_VectorNode(items, index), time))
            return keys, 'curve'
        return keys, 'constant'

    @staticmethod
    def _table_keys(tables_field):
        tables = _list_of(tables_field, (BINType.POINTER, BINType.EMBED))
        if not tables:
            return []
        channels = []
        for table in tables[:4]:
            fields = table.data or []
            channels.append((
                _list_of(_find(fields, KEY_VALUES), (BINType.F32,)) or [],
                _list_of(_find(fields, KEY_TIMES), (BINType.F32,)) or [],
            ))
        count = max((len(values) for values, _ in channels), default=0)
        keys = []
        for index in range(count):
            scatter = [None, None, None, None]
            time = index / (count - 1) if count > 1 else 0.0
            for channel, (values, times) in enumerate(channels):
                if index < len(values):
                    scatter[channel] = (values, index)
                if channel == 0 and index < len(times):
                    time = times[index]
            keys.append(Key(_TableNode(scatter), time))
        return keys

    def keys(self):
        return self.parts()[0]

    def display_keys(self):
        """What the effect shows: the animation when there is one."""
        keys = self.keys()
        animated = [key for key in keys if not key.is_constant]
        return animated or keys

    # recolouring

    def recolor(self, settings, history):
        keys, _ = self.parts()
        if not keys:
            return False
        mode = settings.mode
        if mode == 'override':
            return self._override(keys, settings, history)
        if mode in PALETTE_MODES and not settings.palette:
            return False

        chosen = None
        if mode == 'random':
            chosen = settings.random.choice(settings.palette)[0]
        animated = [key for key in keys if not key.is_constant]

        changed = False
        for key in keys:
            old = key.rgba
            if settings.keeps(old):
                continue
            if mode == 'random':
                new = chosen
            elif mode == 'random_keyframe':
                new = settings.random.choice(settings.palette)[0]
            elif mode in ('linear', 'wrap'):
                # The constant takes the first colour, the animation runs
                # through the palette from its first key to its last.
                index = 0 if key.is_constant else animated.index(key)
                if mode == 'wrap':
                    new = settings.palette[index % len(settings.palette)][0]
                else:
                    last = len(animated) - 1
                    new = sample_palette(settings.palette, index / last if last > 0 else 0.0)
            elif mode == 'shift':
                new = hsl_shift(old, settings.hue, settings.saturation, settings.lightness)
            elif mode == 'shift_hue':
                _, saturation, lightness = to_hsl(old)
                new = from_hsl((settings.target_hue / 360.0) % 1.0, saturation, lightness)
            elif mode == 'inverse':
                new = (clamp(1.0 - old[0]), clamp(1.0 - old[1]), clamp(1.0 - old[2]))
            else:
                raise ValueError(f'hacksaw: Unknown recolor mode: {mode}')
            # Alpha is never recoloured.
            changed |= key.node.set((new[0], new[1], new[2], old[3]), history)
        return changed

    def _override(self, keys, settings, history):
        """Replace the animation with the palette, keeping the old alpha curve."""
        palette = settings.palette
        if all(settings.keeps(key.rgba) for key in keys):
            return False
        curve = [(key.rgba, key.time) for key in keys if not key.is_constant]
        if not curve:
            curve = [(keys[0].rgba, 0.0)]
        curve.sort(key=lambda stop: stop[1])

        fields = _struct_fields(self.field)
        if len(palette) == 1 or not fields:
            # A plain vec4 cannot hold an animation, and neither does one colour.
            changed = False
            for key in keys:
                old = key.rgba
                color = palette[0][0]
                changed |= key.node.set((color[0], color[1], color[2], old[3]), history)
            return changed

        times = [_f32(time) for _, time in palette]
        values = []
        for color, time in palette:
            alpha = sample_palette(curve, time)[3]
            values.append(Vector(_f32(color[0]), _f32(color[1]), _f32(color[2]), _f32(alpha)))

        changed = False
        dynamics = _find(fields, DYNAMICS)
        if dynamics is None:
            dynamics = BINField(DYNAMICS, BINType.POINTER, ANIMATED_COLOR, None, None, [])
            history.insert(fields, dynamics)
            changed = True
        elif not dynamics.data:
            history.set_attribute(dynamics, 'hash_type', ANIMATED_COLOR)
            history.set_attribute(dynamics, 'data', [])
            changed = True
        owner = dynamics.data

        for name, value_type, data in (
            (TIMES, BINType.F32, times),
            (VALUES, BINType.VEC4, values),
        ):
            current = _find(owner, name)
            if current is None:
                history.insert(owner, BINField(name, BINType.LIST, None, None, value_type, data))
                changed = True
                continue
            if value_type == BINType.F32:
                same = current.data == data
            else:
                same = (len(current.data) == len(data) and
                        all(tuple(a) == tuple(b) for a, b in zip(current.data, data)))
            if not same:
                history.set_attribute(current, 'data', data)
                changed = True

        # The tables would take priority over the new values.
        for container in (owner, fields):
            tables = _find(container, PROBABILITY_TABLES)
            if tables is not None:
                history.remove(container, tables)
                changed = True

        constant = _find(fields, CONSTANT_VALUE)
        if constant is not None and constant.type in (BINType.VEC3, BINType.VEC4):
            node = _VectorNode(constant)
            old = node.get()
            first = values[0]
            changed |= node.set((first.x, first.y, first.z, old[3]), history)
        return changed


# ------------------------------------------------------------------- history

class History:
    """Undo and redo as lists of small reversible edits."""

    LIMIT = 100

    def __init__(self):
        self.undo_steps = []
        self.redo_steps = []
        self.current = None
        self.serial = 0         # identifies the document state
        self.next_serial = 0

    def begin(self):
        self.current = []

    def commit(self):
        operations, self.current = self.current, None
        if not operations:
            return False
        self.next_serial += 1
        self.undo_steps.append((operations, self.serial, self.next_serial))
        del self.undo_steps[:-self.LIMIT]
        self.redo_steps.clear()
        self.serial = self.next_serial
        return True

    def set_attribute(self, target, name, value):
        self.current.append(('attribute', target, name, getattr(target, name), value))
        setattr(target, name, value)

    def set_item(self, items, index, value):
        self.current.append(('item', items, index, items[index], value))
        items[index] = value

    def insert(self, items, value):
        self.current.append(('insert', items, len(items), None, value))
        items.append(value)

    def remove(self, items, value):
        index = items.index(value)
        self.current.append(('remove', items, index, value, None))
        del items[index]

    @staticmethod
    def _apply(operation, forward):
        kind, target, key, old, new = operation
        if kind == 'attribute':
            setattr(target, key, new if forward else old)
        elif kind == 'item':
            target[key] = new if forward else old
        elif kind == 'insert':
            if forward:
                target.insert(key, new)
            else:
                del target[key]
        elif forward:       # remove
            del target[key]
        else:
            target.insert(key, old)

    def undo(self):
        if not self.undo_steps:
            return False
        step = self.undo_steps.pop()
        for operation in reversed(step[0]):
            self._apply(operation, False)
        self.serial = step[1]
        self.redo_steps.append(step)
        return True

    def redo(self):
        if not self.redo_steps:
            return False
        step = self.redo_steps.pop()
        for operation in step[0]:
            self._apply(operation, True)
        self.serial = step[2]
        self.undo_steps.append(step)
        return True


# ------------------------------------------------------------------- assets

class Asset:
    """A texture or mesh referenced by an emitter or material."""
    __slots__ = ('label', 'value', 'is_hash')

    def __init__(self, label, value, is_hash):
        self.label = label
        self.value = value      # path, or 16 hex digits for a `file` value
        self.is_hash = is_hash


def collect_assets(fields):
    assets = []
    seen = set()

    def add(name, value, value_type):
        if value_type == BINType.FILE:
            if not isinstance(value, str) or value.strip('0') == '':
                return
            is_hash = True
        elif value_type == BINType.STRING:
            if not value.lower().endswith(ASSET_EXTENSIONS):
                return
            is_hash = False
        else:
            return
        label = _ASSET_LABELS.get(name)
        if label is None:
            label = 'Mesh' if not is_hash and value.lower().endswith(MESH_EXTENSIONS) else 'File'
        key = (label, value.lower())
        if key not in seen:
            seen.add(key)
            assets.append(Asset(label, value, is_hash))

    def visit_value(name, value, value_type):
        if value is None:
            return
        if value_type in (BINType.STRING, BINType.FILE):
            add(name, value, value_type)
        elif isinstance(value, BINField):
            visit_field(value, name)

    def visit_field(field, name):
        field_type = field.type
        if field_type in (BINType.STRING, BINType.FILE):
            add(name, field.data, field_type)
        elif field_type in (BINType.POINTER, BINType.EMBED):
            for child in field.data or ():
                visit_field(child, child.hash)
        elif field_type in (BINType.LIST, BINType.LIST2):
            for value in field.data:
                visit_value(name, value, field.value_type)
        elif field_type == BINType.OPTION:
            visit_value(name, field.data, field.value_type)
        elif field_type == BINType.MAP:
            for key, value in field.data.items():
                visit_value(name, key, field.key_type)
                visit_value(name, value, field.value_type)

    for field in fields or ():
        visit_field(field, field.hash)
    return assets


class AssetResolver:
    """Finds the names and files behind asset values.

    `file` values are xxh64 hashes of the lower case path, so they are matched
    against the files of the mod around the BIN first (repathed files are not in
    any hash list), then against the hash tables.
    """

    MAX_FILES = 200000

    def __init__(self, bin_path):
        self.root = self.find_root(bin_path)
        self.files_by_path = {}     # lower case relative path -> full path
        self.files_by_hash = {}     # 16 hex digits -> (relative path, full path)
        self.names = {}             # 16 hex digits -> path from the hash tables

    @staticmethod
    def find_root(bin_path):
        """(folder, walk_all): the mod folder that holds data/ and assets/."""
        folder = os.path.dirname(os.path.abspath(bin_path))
        current = folder
        while True:
            parent = os.path.dirname(current)
            if parent == current:
                return folder, False
            if os.path.basename(current).lower() in ('data', 'assets'):
                return parent, True
            current = parent

    def index_files(self):
        root, inside_mod = self.root
        if inside_mod:
            starts = [
                entry.path for entry in os.scandir(root)
                if entry.is_dir() and entry.name.lower() in ('data', 'assets')
            ]
        else:
            # A BIN outside a mod folder (say, on the Desktop): only look next to it.
            starts = []
        candidates = [
            (entry.name, entry.path) for entry in os.scandir(root) if entry.is_file()
        ]
        for start in starts:
            for folder, _, names in os.walk(start):
                candidates.extend((name, os.path.join(folder, name)) for name in names)
                if len(candidates) > self.MAX_FILES:
                    break
        for name, path in candidates:
            stem, extension = os.path.splitext(name.lower())
            hashed_name = len(stem) == 16 and all(c in '0123456789abcdef' for c in stem)
            if extension not in ASSET_EXTENSIONS and not hashed_name:
                continue
            relative = lepath.rel(path, root)
            key = relative.lower()
            self.files_by_path[key] = path
            self.files_by_hash[f'{xxh64(key.encode("utf-8")).intdigest():016x}'] = (relative, path)
            if hashed_name:
                self.files_by_hash[stem] = (relative, path)

    def name_of(self, asset):
        """The path of an asset, or its hex hash when nothing knows it."""
        if not asset.is_hash:
            return asset.value
        found = self.files_by_hash.get(asset.value)
        return self.names.get(asset.value) or (found[0] if found else asset.value)

    def file_of(self, asset):
        """The file in the mod folder, or None."""
        if asset.is_hash:
            found = self.files_by_hash.get(asset.value)
            return found[1] if found else None
        return self.files_by_path.get(asset.value.replace('\\', '/').lower())


# ------------------------------------------------------------------- document

class Emitter:
    def __init__(self, system, fields):
        self.system = system
        self.fields = fields
        name = _find(fields, EMITTER_NAME)
        self.name = name.data if name is not None and name.type == BINType.STRING else 'Unnamed'
        # The pointers and lists that hold the colours never change, only what
        # is inside them, so the props are found once.
        self.colors = {}
        for slot, sources in _SLOT_FIELDS.items():
            props = []
            for name, containers in sources:
                for container in containers:
                    holder = fields if container is None else _struct_fields(_find(fields, container))
                    field = _find(holder, name)
                    if field is not None and (
                        field.type in (BINType.VEC3, BINType.VEC4)
                        or (field.type in (BINType.POINTER, BINType.EMBED) and field.data)
                    ):
                        props.append(ColorProp(field))
            if props:
                self.colors[slot] = props

    @property
    def blend_mode(self):
        field = _find(self.fields, BLEND_MODE)
        return field.data if field is not None else 0

    @property
    def enabled(self):
        field = _find(self.fields, DISABLED)
        return field is None or not field.data

    def assets(self):
        return collect_assets(self.fields)


class System:
    def __init__(self, entry):
        self.entry = entry
        name = _find(entry.data, PARTICLE_NAME)
        self.particle_name = (
            name.data if name is not None and name.type == BINType.STRING else None
        )
        self.name = self.particle_name or entry.hash
        self.emitters = []
        for list_name in EMITTER_LISTS:
            items = _list_of(_find(entry.data, list_name), (BINType.POINTER, BINType.EMBED))
            for item in items or ():
                if item.data:
                    self.emitters.append(Emitter(self, item.data))


class Param:
    """A colour parameter of a StaticMaterialDef."""

    def __init__(self, name, prop):
        self.name = name
        self.prop = prop

    @property
    def is_color(self):
        lower = self.name.lower()
        return 'color' in lower or 'colour' in lower


class Material:
    def __init__(self, entry):
        self.entry = entry
        name = _find(entry.data, NAME)
        self.raw_name = name.data if name is not None else None
        if name is not None and name.type == BINType.STRING:
            self.name = name.data
        else:
            self.name = entry.hash
        self.params = []
        items = _list_of(_find(entry.data, PARAM_VALUES), (BINType.POINTER, BINType.EMBED))
        for item in items or ():
            fields = item.data or []
            value = _find(fields, VALUE)
            if value is None or value.type not in (BINType.VEC3, BINType.VEC4):
                continue
            param_name = _find(fields, NAME)
            self.params.append(Param(
                str(param_name.data) if param_name is not None else 'Unnamed',
                ColorProp(value),
            ))

    def assets(self):
        return collect_assets(self.entry.data)


def read_bin(path):
    """Read a BIN that is going to be written back.

    Never skips an object it cannot read: saving would throw it away.
    """
    with open(path, 'rb') as source:
        data = source.read()
    try:
        bin_file = bin_fast.parse(data)
    except Exception:
        bin_file = BIN().read(path, fast_hash_width=True)
    if bin_file.links is None:
        bin_file.links = []
    return bin_file


def _file_signature(path):
    stat = os.stat(path)
    return stat.st_mtime_ns, stat.st_size


class Document:
    """One open BIN."""

    def __init__(self, path):
        self.path = lepath.abs(path)
        self.signature = _file_signature(self.path)
        self.bin = read_bin(self.path)
        self.systems = []
        self.materials = []
        for entry in self.bin.entries:
            if entry.type == VFX_SYSTEM:
                system = System(entry)
                if system.emitters:
                    self.systems.append(system)
            elif entry.type == STATIC_MATERIAL:
                material = Material(entry)
                if material.params:
                    self.materials.append(material)
        self.history = History()
        self.saved_serial = 0
        self.backed_up = False
        self.resolver = AssetResolver(self.path)

    def emitters(self):
        return [emitter for system in self.systems for emitter in system.emitters]

    def resolve_names(self):
        """Index the mod folder and look up names in the hash tables."""
        self.resolver.index_files()
        entry_hashes = set()
        for system in self.systems:
            if system.particle_name is None:
                entry_hashes.add(system.entry.hash)
        for material in self.materials:
            entry_hashes.add(material.entry.hash)
        file_hashes = set()
        for owner in self.emitters() + self.materials:
            file_hashes.update(asset.value for asset in owner.assets() if asset.is_hash)
        for material in self.materials:
            if isinstance(material.raw_name, str) and len(material.raw_name) == 16:
                file_hashes.add(material.raw_name)

        if not entry_hashes and not file_hashes:
            return
        hash_helper.init(create_dirs=False)
        tables = hash_helper.CustomHashes.read_matching_bin_hashes(entry_hashes, file_hashes)
        for filename in hash_helper.WAD_HASHES:
            self.resolver.names.update(tables.get(filename, {}))
        entry_names = {}
        for filename in hash_helper.BIN_HASHES:
            entry_names.update(tables.get(filename, {}))
        for system in self.systems:
            if system.particle_name is None:
                system.name = entry_names.get(system.entry.hash, system.name)
        for material in self.materials:
            if material.name == material.entry.hash:
                material.name = (
                    entry_names.get(material.entry.hash)
                    or self.resolver.names.get(material.raw_name)
                    or material.name
                )

    # edits, each call is one undo step

    def _edit(self, action):
        self.history.begin()
        try:
            result = action()
        except Exception:
            # Leave nothing half done.
            if self.history.commit():
                self.history.undo()
                self.history.redo_steps.pop()
            raise
        self.history.commit()
        return result

    def recolor(self, props, settings):
        """Recolor the props, returns how many changed."""
        return self._edit(
            lambda: sum(1 for prop in props if prop.recolor(settings, self.history))
        )

    def set_key(self, prop, index, rgba):
        """Set one key of a prop to an exact colour, alpha included."""
        def action():
            keys = prop.keys()
            if 0 <= index < len(keys):
                return keys[index].node.set(rgba, self.history)
            return False
        return self._edit(action)

    def set_blend_mode(self, emitters, mode):
        mode = int(clamp(mode, 0, 255))

        def action():
            changed = 0
            for emitter in emitters:
                field = _find(emitter.fields, BLEND_MODE)
                if field is None:
                    if mode == 0:
                        continue
                    self.history.insert(
                        emitter.fields, BINField(BLEND_MODE, BINType.U8, None, None, None, mode))
                elif field.data == mode:
                    continue
                else:
                    self.history.set_attribute(field, 'data', mode)
                changed += 1
            return changed
        return self._edit(action)

    def set_enabled(self, emitters, enabled):
        def action():
            changed = 0
            for emitter in emitters:
                field = _find(emitter.fields, DISABLED)
                if field is None:
                    if enabled:
                        continue
                    self.history.insert(
                        emitter.fields, BINField(DISABLED, BINType.BOOL, None, None, None, True))
                elif bool(field.data) == (not enabled):
                    continue
                else:
                    self.history.set_attribute(field, 'data', not enabled)
                changed += 1
            return changed
        return self._edit(action)

    def copy_colors(self, source_path):
        """Take the colours of matching emitters and materials from another BIN.

        Systems and materials match by entry hash, else by particle name.
        Emitters match by name (and order among emitters with the same name).
        Returns (copied colours, matched emitters).
        """
        source = Document(source_path)
        by_hash = {system.entry.hash: system for system in source.systems}
        by_name = {system.particle_name: system for system in source.systems
                   if system.particle_name}

        def named(emitters):
            seen = {}
            result = {}
            for emitter in emitters:
                number = seen.get(emitter.name, 0)
                seen[emitter.name] = number + 1
                result[emitter.name, number] = emitter
            return result

        def copy_field(target, other):
            if target.type != other.type:
                return False
            if _snapshot(target) == _snapshot(other):
                return False
            for name in ('hash_type', 'data'):
                self.history.set_attribute(target, name, copy.deepcopy(getattr(other, name)))
            return True

        def action():
            copied = matched = 0
            for system in self.systems:
                other = by_hash.get(system.entry.hash) or by_name.get(system.particle_name)
                if other is None:
                    continue
                others = named(other.emitters)
                for key, emitter in named(system.emitters).items():
                    match = others.get(key)
                    if match is None:
                        continue
                    matched += 1
                    for slot, props in emitter.colors.items():
                        for prop, source_prop in zip(props, match.colors.get(slot, ())):
                            copied += copy_field(prop.field, source_prop.field)
            materials = {material.entry.hash: material for material in source.materials}
            for material in self.materials:
                other = materials.get(material.entry.hash)
                if other is None:
                    continue
                params = {param.name: param for param in other.params}
                for param in material.params:
                    match = params.get(param.name)
                    if match is not None and param.is_color:
                        copied += copy_field(param.prop.field, match.prop.field)
            return copied, matched
        return self._edit(action)

    def undo(self):
        return self.history.undo()

    def redo(self):
        return self.history.redo()

    # saving

    @property
    def dirty(self):
        return self.history.serial != self.saved_serial

    def changed_on_disk(self):
        try:
            return _file_signature(self.path) != self.signature
        except OSError:
            return False

    def backup_path(self):
        return lepath.join(os.path.dirname(self.path), 'hs_backup_' + os.path.basename(self.path))

    def save(self, backup=True):
        if backup and not self.backed_up and os.path.isfile(self.path):
            shutil.copy2(self.path, self.backup_path())
            self.backed_up = True
            print(f'hacksaw: Finish: Backup {self.path} -> {self.backup_path()}.')
        temporary = self.path + '.tmp'
        try:
            bin_fast.write(self.bin, temporary)
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
        self.signature = _file_signature(self.path)
        self.saved_serial = self.history.serial
        print(f'hacksaw: Finish: Save {self.path}.')


# ------------------------------------------------------------------- palettes

PALETTE_FILE = './pref/hacksaw_palettes.json'
MAX_PALETTE_COLORS = 20
_DISTORTION = re.compile(
    r'distort|distord|warp|refract|heathaze|heat_haze'
    r'|(^|[_\-\s.])(dist|dsrt|dstrt)([_\-\s.]|$)'
)


def is_distortion(name):
    """Distortion textures hold directions, not colours."""
    return _DISTORTION.search(name.lower()) is not None


def even_palette(colors):
    """[rgba] -> [(rgba, time)] with evenly spaced times."""
    colors = list(colors)[:MAX_PALETTE_COLORS]
    last = len(colors) - 1
    return [(tuple(color), index / last if last > 0 else 0.0)
            for index, color in enumerate(colors)]


def hex_to_rgba(text):
    text = text.strip().lstrip('#')
    if len(text) not in (6, 8):
        raise ValueError(f'Not a colour: {text}')
    values = [int(text[i:i + 2], 16) / 255 for i in range(0, len(text), 2)]
    return tuple(values) if len(values) == 4 else (*values, 1.0)


def _parse_color(entry):
    """(rgba, time or None) from the formats of LtMAO, Hacksaw and Quartz."""
    if isinstance(entry, str):
        return hex_to_rgba(entry), None
    time = None
    if isinstance(entry, dict):
        time = entry.get('time')
        if entry.get('vec4'):
            values = entry['vec4']
        elif entry.get('rgba'):
            values = entry['rgba']
        elif 'r' in entry:
            values = [entry['r'], entry['g'], entry['b']]
            alpha = entry.get('a', 1.0)
            if max(values) > 1:     # Hacksaw: 0-255 with alpha 0-100
                values = [value / 255 for value in values]
                alpha = alpha / 100 if alpha > 1 else alpha
            values.append(alpha)
        else:
            return hex_to_rgba(entry['hex']), time
    else:
        values = entry
        if len(values) == 5:        # LtMAO: r, g, b, a, time
            values, time = values[:4], values[4]
    rgba = [float(value) for value in values[:4]]
    while len(rgba) < 4:
        rgba.append(1.0)
    return tuple(clamp(value) for value in rgba), None if time is None else float(time)


def _parse_palette(colors):
    parsed = [_parse_color(entry) for entry in colors][:MAX_PALETTE_COLORS]
    if not parsed:
        raise ValueError('Empty palette.')
    if any(time is None for _, time in parsed):
        return even_palette(rgba for rgba, _ in parsed)
    return sorted(((rgba, clamp(time)) for rgba, time in parsed), key=lambda stop: stop[1])


def read_palette_file(path):
    """{name: [(rgba, time)]} from a palette JSON file."""
    with open(path, 'r', encoding='utf-8-sig') as source:
        data = json.load(source)
    fallback = os.path.splitext(os.path.basename(path))[0]
    if isinstance(data, dict) and ('colors' in data or 'palette' in data or 'Palette' in data):
        data = [data]
    if isinstance(data, dict):
        entries = list(data.items())
    else:
        entries = []
        for index, item in enumerate(data):
            name = item.get('Name') or item.get('name') or f'{fallback} {index + 1}'
            colors = item.get('Palette') or item.get('palette') or item.get('colors')
            entries.append((name, colors))
    return {str(name): _parse_palette(colors) for name, colors in entries if colors}


def write_palette_file(path, palettes):
    data = {
        name: [[*(round(value, 6) for value in rgba), round(time, 6)] for rgba, time in stops]
        for name, stops in palettes.items()
    }
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    temporary = path + '.tmp'
    with open(temporary, 'w', encoding='utf-8') as output:
        json.dump(data, output, indent=1)
    os.replace(temporary, path)


def load_palettes():
    if not os.path.isfile(PALETTE_FILE):
        return {}
    return read_palette_file(PALETTE_FILE)


def _snapshot(value):
    """Comparable form of a BIN value."""
    if isinstance(value, BINField):
        return (value.hash, value.type, value.hash_type, value.key_type,
                value.value_type, _snapshot(value.data))
    if isinstance(value, list):
        return [_snapshot(item) for item in value]
    if isinstance(value, dict):
        return [(_snapshot(k), _snapshot(v)) for k, v in value.items()]
    if isinstance(value, Vector):
        return value.x, value.y, value.z, value.w
    return value
