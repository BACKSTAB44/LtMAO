#!/usr/bin/env python3
"""
Legacy Riot r3d2blnd decoder — evidence-annotated v3.

Ground truth used for semantic names in this file:
  * Legacy corpus: 788 BLND files from patch 4.21.
  * Modern comparison corpus: patch 8.19 BIN/PY graphs.
  * Strong direct graph matches: Braum, Kalista, Yasuo.
  * Additional corroboration: Azir, Gnar/GnarBig, Vel'Koz, Ezreal/TPA/Pulsefire,
    SRU monsters and 4.21 minion skeletons.

Policy used here:
  * A field gets a modern semantic name only when direct old<->modern evidence supports it.
  * Fields without enough evidence keep an unknown_* name and an adjacent *_comment.
  * "Confirmed" means format/semantic behavior is supported by direct matching evidence.
    It does NOT mean we know Riot's original C++ member name.
"""

import argparse
import re
import json
import struct
from pathlib import Path

MAGIC = b"r3d2blnd"


# ---------------------------------------------------------------------------
# Primitive readers
# ---------------------------------------------------------------------------

def u32(b, o): return struct.unpack_from('<I', b, o)[0]
def i32(b, o): return struct.unpack_from('<i', b, o)[0]
def f32(b, o): return struct.unpack_from('<f', b, o)[0]
def u16(b, o): return struct.unpack_from('<H', b, o)[0]


def cstr(b, o):
    if o is None or o < 0 or o >= len(b):
        return None
    e = b.find(b'\0', o)
    if e < 0:
        e = len(b)
    return b[o:e].decode('utf-8', 'replace')


def rel32_target(b, field_off):
    """Self-relative signed 32-bit pointer: target = address_of_field + rel32."""
    r = i32(b, field_off)
    return None if r == 0 else field_off + r


# ---------------------------------------------------------------------------
# Hashes confirmed by old/new comparisons
# ---------------------------------------------------------------------------

def fnv1a_lower(s: str) -> int:
    """
    Lowercase 32-bit FNV-1a.

    Confirmed for legacy clip/resource/track/skeleton-path hashes and modern graph
    keys. Examples originally verified on Ezreal and then reused across the corpus.
    """
    h = 0x811c9dc5
    for x in s.lower().encode('utf-8'):
        h ^= x
        h = (h * 0x01000193) & 0xffffffff
    return h


def fnv1_lower(s: str) -> int:
    """
    Lowercase 32-bit FNV-1.

    Confirmed for legacy event-name lookup tables. This is intentionally FNV-1,
    not FNV-1a.
    """
    h = 0x811c9dc5
    for x in s.lower().encode('utf-8'):
        h = (h * 0x01000193) & 0xffffffff
        h ^= x
    return h


def elf32_lower(s: str) -> int:
    """
    Lowercase ELF hash used by SubmeshVisibilityEventData show/hide material names.

    Confirmed against 58 directly matched old<->modern events.
    """
    h = 0
    for c in s.lower().encode('utf-8'):
        h = ((h << 4) + c) & 0xffffffff
        x = h & 0xF0000000
        if x:
            h ^= (x >> 24)
            h &= ~x
    return h & 0xffffffff


# ---------------------------------------------------------------------------
# Evidence summary embedded in every translation
# ---------------------------------------------------------------------------

FORMAT_EVIDENCE = {
    'legacy_corpus': '788 BLND files, patch 4.21',
    'modern_comparison': 'patch 8.19 BIN/PY',
    'primary_direct_matches': ['Braum', 'Kalista', 'Yasuo'],
    'clip_type_ids_confirmed': {
        '1': 'AtomicClipData',
        '2': 'SelectorClipData',
        '3': 'SequencerClipData',
        '4': 'ParallelClipData',
        '6': 'ParametricClipData',
        '7': 'ConditionBoolClipData',
        '8': 'ConditionFloatClipData',
    },
    'event_type_ids_confirmed': {
        '1': 'SoundEventData',
        '2': 'ParticleEventData',
        '3': 'SubmeshVisibilityEventData',
        '4': 'FadeEventData',
        '5': 'JointSnapEventData',
        '6': 'EnableLookAtEventData',
    },
    'important_confirmations': [
        'TimeBlend record +0x0C = TimeBlendData.mTime; Braum matches 1806/1806 keys and times.',
        'Header +0x20 = transition-source group count; +0x40 points to the transition table.',
        'Header +0x34 = mUseCascadeBlend; +0x38 = mCascadeBlendValue (VelKoz direct match).',
        'ConditionFloatPair +0x08 = mHoldAnimationToHigher; all 13 non-zero legacy occurrences match SRU modern graphs.',
        'Mask remap second column maps mask-weight slot -> skeleton joint index; six non-identity minion masks verify as full SKL permutations.',
    ],
}


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

def parse_event(b, e, index):
    """Parse one event record using only semantically supported fields."""
    unknown_00 = u32(b, e + 0x00)
    type_id = u32(b, e + 0x04)
    flags = u32(b, e + 0x08)
    start = f32(b, e + 0x0c)
    name_rel = u32(b, e + 0x10)
    name = cstr(b, e + name_rel) if name_rel else None

    rec = {
        'index': index,
        'offset': e,
        'unknown_00': unknown_00,
        'unknown_00_comment': 'UNKNOWN: event record +0x00 structurally present; no semantic mapping proven.',
        'type_id': type_id,
        'event_flags_raw': flags,
        'start_frame': start,
        'name': name,
        'modern_name_hash_fnv1a': f'0x{fnv1a_lower(name):08x}' if name else None,
        'legacy_lookup_hash_fnv1': f'0x{fnv1_lower(name):08x}' if name else None,
    }

    if type_id == 1:
        # Confirmed from Azir/Gnar old<->modern matches.
        sound_rel = u32(b, e + 0x14)
        rec.update({
            'type': 'SoundEventData',
            'sound_name': cstr(b, e + sound_rel) if sound_rel else None,
            'is_loop': bool(flags & 1),
            'is_kill_event': bool(flags & 2),
            'event_flags_comment': (
                'CONFIRMED for Sound events: bit0=mIsLoop, bit1=mIsKillEvent; '
                '18/18 directly matched Sound events agreed.'
            ),
            'unknown_flag_bits': flags & ~3,
        })

    elif type_id == 2:
        # Confirmed with Ezreal Pulsefire and SRU monsters.
        effect_rel = u32(b, e + 0x14)
        bone_rel = u32(b, e + 0x18)
        target_bone_rel = u32(b, e + 0x1c)
        rec.update({
            'type': 'ParticleEventData',
            'effect_name': cstr(b, e + effect_rel) if effect_rel else None,
            'bone_name': cstr(b, e + bone_rel) if bone_rel else None,
            'target_bone_name': cstr(b, e + target_bone_rel) if target_bone_rel else None,
            'end_frame': f32(b, e + 0x20),
            'is_loop': bool(flags & 1),
            'is_kill_event': bool(flags & 2),
            'is_detachable': bool(flags & 4),
            'event_flags_comment': (
                'CONFIRMED: bit0=mIsLoop, bit1=mIsKillEvent; bit2=mIsDetachable. '
                'Detachable bit verified on 6/6 directly matching SRU events.'
            ),
            'unknown_flag_bits': flags & ~7,
        })

    elif type_id == 3:
        # Confirmed against 58 old<->modern SubmeshVisibility events.
        rec.update({
            'type': 'SubmeshVisibilityEventData',
            'end_frame': f32(b, e + 0x14),
            'show_submesh_hash_elf32': f'0x{u32(b, e + 0x18):08x}',
            'hide_submesh_hash_elf32': f'0x{u32(b, e + 0x1c):08x}',
            'event_flags_comment': (
                'UNKNOWN SEMANTICS HERE: +0x08 is retained raw. The common bit layout '
                'is proven for Sound/Particle, but not promoted for this class without direct evidence.'
            ),
        })

    elif type_id == 4:
        # Confirmed with SRU_BlueMini / SRU_BlueMini2.
        rec.update({
            'type': 'FadeEventData',
            'time_to_fade': f32(b, e + 0x14),
            'target_alpha': f32(b, e + 0x18),
            'end_frame': f32(b, e + 0x1c),
            'event_flags_comment': 'UNKNOWN SEMANTICS: +0x08 not independently mapped for FadeEventData.',
        })

    elif type_id == 5:
        # Confirmed against 46 JointSnap events using actual legacy SKL joint tables.
        packed = u32(b, e + 0x18)
        rec.update({
            'type': 'JointSnapEventData',
            'end_frame': f32(b, e + 0x14),
            'joint_to_override_index': packed & 0xffff,
            'joint_to_snap_to_index': (packed >> 16) & 0xffff,
            'packed_joint_indices': f'0x{packed:08x}',
            'joint_index_comment': (
                'CONFIRMED 46/46: low16=mJointNameToOverride SKL index; '
                'high16=mJointNameToSnapTo SKL index.'
            ),
            'event_flags_comment': 'UNKNOWN SEMANTICS: +0x08 not independently mapped for JointSnapEventData.',
        })

    elif type_id == 6:
        # Confirmed from all eight legacy type-6 events (Blue/Dragon/Baron).
        rec.update({
            'type': 'EnableLookAtEventData',
            'end_frame': f32(b, e + 0x14),
            'enable_look_at': bool(u32(b, e + 0x18)),
            'lock_current_values': bool(u32(b, e + 0x1c)),
            'event_flags_comment': (
                'UNKNOWN: +0x08 has not been semantically proven for EnableLookAtEventData. '
                'Do not automatically treat it as the Sound/Particle flag field.'
            ),
        })

    else:
        rec.update({
            'type': f'UnknownEventType{type_id}',
            'type_comment': 'No matching type ID was observed in the 4.21 corpus mapping set.',
        })

    return rec


def parse_event_bundle(b, off, bundle_index):
    size = u32(b, off)
    event_count = u16(b, off + 0x0e)
    stored_index = u32(b, off + 0x10)
    event_offsets_rel = u32(b, off + 0x14)
    event_data_rel = u32(b, off + 0x18)
    hash_table_rel = u32(b, off + 0x1c)
    frame_table_rel = u32(b, off + 0x20)
    clip_name_rel = u32(b, off + 0x24)

    event_rels = [u32(b, off + event_offsets_rel + 4*j) for j in range(event_count)]
    events = [parse_event(b, off + erel, j) for j, erel in enumerate(event_rels)]
    for ev, erel in zip(events, event_rels):
        ev['relative_offset'] = erel

    # Confirmed lookup: [event_index, FNV-1(lowercase event name)], sorted by hash.
    hash_lookup = []
    if hash_table_rel:
        hbase = off + hash_table_rel
        for j in range(event_count):
            idx = u32(b, hbase + j*8)
            hv = u32(b, hbase + j*8 + 4)
            nm = events[idx]['name'] if 0 <= idx < len(events) else None
            hash_lookup.append({
                'event_index': idx,
                'hash': f'0x{hv:08x}',
                'event_name': nm,
                'hash_verified': nm is not None and hv == fnv1_lower(nm),
            })

    # Confirmed lookup: [event_index, startFrame], sorted by trigger frame.
    frame_lookup = []
    if frame_table_rel:
        fbase = off + frame_table_rel
        for j in range(event_count):
            idx = u32(b, fbase + j*8)
            frame = f32(b, fbase + j*8 + 4)
            frame_lookup.append({
                'event_index': idx,
                'start_frame': frame,
                'event_name': events[idx]['name'] if 0 <= idx < len(events) else None,
                'matches_event': 0 <= idx < len(events) and abs(frame - events[idx]['start_frame']) < 1e-6,
            })

    return {
        'index': bundle_index,
        'offset': off,
        'size': size,
        'unknown_04': u32(b, off + 4),
        'unknown_04_comment': 'UNKNOWN: event-bundle metadata; no semantic mapping proven.',
        'unknown_08': u32(b, off + 8),
        'unknown_08_comment': 'UNKNOWN: event-bundle metadata; no semantic mapping proven.',
        'unknown_u16_0c': u16(b, off + 0x0c),
        'unknown_u16_0c_comment': 'UNKNOWN: event-bundle metadata; no semantic mapping proven.',
        'event_count': event_count,
        'stored_index': stored_index,
        'event_offsets_rel': event_offsets_rel,
        'event_data_rel': event_data_rel,
        'hash_table_rel': hash_table_rel,
        'frame_table_rel': frame_table_rel,
        'clip_name_rel': clip_name_rel,
        'clip_name': cstr(b, off + clip_name_rel) if clip_name_rel else None,
        'unknown_28': u32(b, off + 0x28),
        'unknown_28_comment': 'UNKNOWN: no semantic mapping proven.',
        'unknown_2c': u32(b, off + 0x2c),
        'unknown_2c_comment': 'UNKNOWN: no semantic mapping proven.',
        'events': events,
        'legacy_name_lookup': hash_lookup,
        'start_frame_lookup': frame_lookup,
    }


# ---------------------------------------------------------------------------
# BLND graph
# ---------------------------------------------------------------------------

def parse_blnd(path):
    b = Path(path).read_bytes()
    if b[:8] != MAGIC:
        raise ValueError('not an r3d2blnd file')

    clip_count = u32(b, 0x18)
    time_blend_count = u32(b, 0x1c)
    transition_source_group_count = u32(b, 0x20)
    track_count = u32(b, 0x24)
    resource_count = u32(b, 0x28)
    mask_count = u32(b, 0x2c)
    event_bundle_count = u32(b, 0x30)

    transition_base = rel32_target(b, 0x40)
    track_base = rel32_target(b, 0x44)
    clip_ptr_base = rel32_target(b, 0x48)
    mask_ptr_base = rel32_target(b, 0x4c)
    event_ptr_base = rel32_target(b, 0x50)
    resource_runtime_base = rel32_target(b, 0x54)
    resource_count_2 = u32(b, 0x58)
    resource_table = rel32_target(b, 0x5c)
    skeleton_hash = u32(b, 0x60)
    skeleton_off = rel32_target(b, 0x64)
    skeleton = cstr(b, skeleton_off) if skeleton_off else None

    # -----------------------------------------------------------------------
    # TimeBlendData table
    # Serialized entries are exactly 16 bytes. +0x0C was proven to be mTime.
    # +0x08 is zero in all 56,099 legacy TimeBlend records and remains unknown.
    # -----------------------------------------------------------------------
    time_blends = []
    for j in range(time_blend_count):
        off = 0x6c + j*16
        src, dst, unknown_08 = struct.unpack_from('<III', b, off)
        m_time = f32(b, off + 0x0c)
        time_blends.append({
            'source_index': src,
            'destination_index': dst,
            'unknown_08': unknown_08,
            'unknown_08_comment': (
                'UNKNOWN: 0 in all 56,099 TimeBlend records from the 4.21 corpus. '
                'Could be reserved/runtime metadata; no value variation exists to correlate.'
            ),
            'm_time': m_time,
            'm_time_comment': (
                'CONFIRMED TimeBlendData.mTime. Braum 4.21->8.19 matched all 1806 '
                'source/destination keys and all corresponding times.'
            ),
            'offset': off,
        })

    # -----------------------------------------------------------------------
    # TransitionClipBlendData legacy table.
    # +0x20 is number of source groups; +0x40 is pointer to this table.
    # Source record: sourceClipIndex, transitionCount, rel32 pair-list pointer.
    # Pair: destinationClipIndex, transitionClipIndex.
    # Kalista: 17 source groups / 40 pairs -> 40 modern TransitionClipBlendData.
    # Azir: 25 groups / 75 old pairs; 72 survived modern, exactly excluding 3
    # transitions sourced from the removed Stunned clip.
    # -----------------------------------------------------------------------
    transition_groups = []
    transition_pairs_flat = []
    if transition_source_group_count and transition_base:
        for j in range(transition_source_group_count):
            roff = transition_base + j*12
            source_idx = u32(b, roff + 0x00)
            pair_count = u32(b, roff + 0x04)
            pair_base = rel32_target(b, roff + 0x08)
            pairs = []
            if pair_base is not None:
                for k in range(pair_count):
                    poff = pair_base + k*8
                    dest_idx = u32(b, poff)
                    trans_idx = u32(b, poff + 4)
                    pair = {
                        'destination_index': dest_idx,
                        'transition_clip_index': trans_idx,
                        'offset': poff,
                    }
                    pairs.append(pair)
                    transition_pairs_flat.append({
                        'source_index': source_idx,
                        **pair,
                    })
            transition_groups.append({
                'source_index': source_idx,
                'transition_count': pair_count,
                'pair_table_offset': pair_base,
                'pairs': pairs,
                'offset': roff,
            })

    # -----------------------------------------------------------------------
    # Tracks
    # -----------------------------------------------------------------------
    tracks = []
    track_addr_to_index = {}
    off = track_base
    for j in range(track_count):
        size = u32(b, off)
        rec = {
            'index': j,
            'offset': off,
            'size': size,
            'weight': f32(b, off + 4),
            'blend_mode': u32(b, off + 8),
            'priority': u32(b, off + 12),
            'name': cstr(b, off + 16),
        }
        rec['hash'] = f'0x{fnv1a_lower(rec["name"]):08x}'
        tracks.append(rec)
        track_addr_to_index[off] = j
        off += size

    # -----------------------------------------------------------------------
    # Animation resources
    # -----------------------------------------------------------------------
    resources = []
    for j in range(resource_count):
        off = resource_table + j*8
        hv = u32(b, off)
        sp = rel32_target(b, off + 4)
        s = cstr(b, sp)
        resources.append({
            'index': j,
            'hash': f'0x{hv:08x}',
            'path': s,
            'hash_verified': s is not None and hv == fnv1a_lower(s),
            'offset': off,
        })

    resource_runtime_slots = []
    if resource_runtime_base:
        resource_runtime_slots = [u32(b, resource_runtime_base + 4*j) for j in range(resource_count)]

    # -----------------------------------------------------------------------
    # Masks
    # -----------------------------------------------------------------------
    masks = []
    mask_addr_to_index = {}
    if mask_count:
        rels = [u32(b, mask_ptr_base + j*4) for j in range(mask_count)]
        starts = [mask_ptr_base + r for r in rels]
        for j, off in enumerate(starts):
            size = u32(b, off)
            bone_count = u16(b, off + 14)
            weights_rel = u32(b, off + 20)
            aux_rel = u32(b, off + 24)
            remap_rel = u32(b, off + 28)
            name = cstr(b, off + 32)
            weights = list(struct.unpack_from('<' + 'f'*bone_count, b, off + weights_rel))
            aux = [list(struct.unpack_from('<II', b, off + aux_rel + k*8)) for k in range(bone_count)]
            remap_raw = [list(struct.unpack_from('<II', b, off + remap_rel + k*8)) for k in range(bone_count)]
            joint_remap = [
                {'mask_index': a, 'skeleton_joint_index': z}
                for a, z in remap_raw
            ]
            rec = {
                'index': j,
                'offset': off,
                'size': size,
                'name': name,
                'hash': f'0x{fnv1a_lower(name):08x}',
                'id': u32(b, off + 16),
                'bone_count': bone_count,
                'weights': weights,
                'unknown_header_04': f'0x{u32(b, off + 4):08x}',
                'unknown_header_04_comment': 'UNKNOWN: mask record field structurally identified; semantic meaning not proven.',
                'unknown_header_08': u32(b, off + 8),
                'unknown_header_08_comment': 'UNKNOWN: mask record field structurally identified; semantic meaning not proven.',
                'unknown_header_u16_0c': u16(b, off + 12),
                'unknown_header_u16_0c_comment': 'UNKNOWN: mask record field structurally identified; semantic meaning not proven.',
                'unknown_aux_pairs': aux,
                'unknown_aux_pairs_comment': (
                    'UNKNOWN: every pair is {0,0} in all 435 masks from the 4.21 corpus; '
                    'no variation exists to infer semantics.'
                ),
                'joint_remap': joint_remap,
                'joint_remap_comment': (
                    'CONFIRMED FUNCTIONALLY: mask weight slot -> SKL joint index. '
                    '429/435 masks are identity; the six non-identity minion masks are '
                    'complete permutations of their actual 4.21 SKL joint tables.'
                ),
            }
            masks.append(rec)
            mask_addr_to_index[off] = j

    # -----------------------------------------------------------------------
    # Event bundles
    # -----------------------------------------------------------------------
    event_bundles = []
    event_addr_to_index = {}
    if event_bundle_count and event_ptr_base:
        for j in range(event_bundle_count):
            # Legacy event-bundle pointer entries are relative to the table base.
            rel = i32(b, event_ptr_base + j*4)
            target = None if rel == 0 else event_ptr_base + rel
            if target is None:
                continue
            rec = parse_event_bundle(b, target, j)
            event_bundles.append(rec)
            event_addr_to_index[target] = j

    # -----------------------------------------------------------------------
    # Clips
    # -----------------------------------------------------------------------
    clip_rels = [u32(b, clip_ptr_base + j*4) for j in range(clip_count)]
    clip_starts = [clip_ptr_base + r for r in clip_rels]
    clips = []

    for j, off in enumerate(clip_starts):
        size = u32(b, off)
        flags = u32(b, off + 4)
        stored_index = u32(b, off + 8)
        name_rel = u32(b, off + 12)
        payload_rel = u32(b, off + 16)
        name = cstr(b, off + name_rel)
        p = off + payload_rel
        typ = u32(b, p)

        rec = {
            'index': j,
            'stored_index': stored_index,
            'offset': off,
            'size': size,
            'name': name,
            'hash': f'0x{fnv1a_lower(name):08x}',
            'flags': flags,
            'flags_comment': 'CONFIRMED mapping to modern clip mFlags.',
            'type_id': typ,
        }

        if typ == 1:
            # AtomicClipData.
            event_ptr = rel32_target(b, p + 0x14)
            mask_ptr = rel32_target(b, p + 0x18)
            track_ptr = rel32_target(b, p + 0x1c)
            ridx = u32(b, p + 0x10)
            ebidx = event_addr_to_index.get(event_ptr) if event_ptr else None
            rec.update({
                'type': 'AtomicClipData',
                'unknown_04': u32(b, p + 0x04),
                'unknown_04_comment': 'UNKNOWN: no semantic mapping proven.',
                'frame_count': u32(b, p + 0x08),
                'tick_duration': f32(b, p + 0x0c),
                'resource_index': ridx,
                'animation_path': resources[ridx]['path'] if ridx < len(resources) else None,
                'event_bundle_index': ebidx,
                'event_bundle_offset': event_ptr,
                'event_count': event_bundles[ebidx]['event_count'] if ebidx is not None and ebidx < len(event_bundles) else 0,
                'mask_index': mask_addr_to_index.get(mask_ptr) if mask_ptr else None,
                'mask_name': masks[mask_addr_to_index[mask_ptr]]['name'] if mask_ptr in mask_addr_to_index else None,
                'track_index': track_addr_to_index.get(track_ptr) if track_ptr else None,
                'track_name': tracks[track_addr_to_index[track_ptr]]['name'] if track_ptr in track_addr_to_index else None,
                'tail_unknown': [u32(b, p + x) for x in (0x20, 0x24, 0x28, 0x2c, 0x30)],
                'tail_unknown_comment': (
                    'UNKNOWN: trailing Atomic fields are structurally present; '
                    'current samples do not provide enough variation to assign semantics.'
                ),
            })

        elif typ == 2:
            # SelectorClipData: exact probabilities verified with Kalista etc.
            cnt = u32(b, p + 0x08)
            pairs = []
            for k in range(cnt):
                q = p + 0x0c + k*8
                pairs.append({
                    'clip_index': u32(b, q),
                    'probability': f32(b, q + 4),
                })
            rec.update({
                'type': 'SelectorClipData',
                'unknown_04': u32(b, p + 0x04),
                'unknown_04_comment': (
                    'UNKNOWN: zero in all 392 observed type-2 examples in the 4.21 corpus.'
                ),
                'pair_count': cnt,
                'selector_pairs': pairs,
            })

        elif typ in (3, 4):
            cnt = u32(b, p + 0x08)
            children = [u32(b, p + 0x0c + 4*k) for k in range(cnt)]
            rec.update({
                'type': 'SequencerClipData' if typ == 3 else 'ParallelClipData',
                'unknown_04': u32(b, p + 0x04),
                'unknown_04_comment': 'UNKNOWN: no independent semantic mapping proven.',
                'child_count': cnt,
                'children': children,
            })

        elif typ == 6:
            # ParametricClipData; field-for-field direct matches across candidate champs.
            cnt = u32(b, p + 0x04)
            updater = u32(b, p + 0x08)
            mask_ptr = rel32_target(b, p + 0x0c)
            track_ptr = rel32_target(b, p + 0x10)
            pairs = []
            for k in range(cnt):
                q = p + 0x14 + k*8
                pairs.append({'clip_index': u32(b, q), 'value': f32(b, q + 4)})
            rec.update({
                'type': 'ParametricClipData',
                'pair_count': cnt,
                'updater_type': updater,
                'mask_index': mask_addr_to_index.get(mask_ptr) if mask_ptr else None,
                'mask_name': masks[mask_addr_to_index[mask_ptr]]['name'] if mask_ptr in mask_addr_to_index else None,
                'track_index': track_addr_to_index.get(track_ptr) if track_ptr else None,
                'track_name': tracks[track_addr_to_index[track_ptr]]['name'] if track_ptr in track_addr_to_index else None,
                'parametric_pairs': pairs,
            })

        elif typ == 7:
            # ConditionBoolClipData.
            cnt = u32(b, p + 0x08)
            pairs = []
            for k in range(cnt):
                q = p + 0x14 + k*8
                pairs.append({
                    'clip_index': u32(b, q),
                    'condition': bool(u32(b, q + 4)),
                    'condition_raw': u32(b, q + 4),
                })
            rec.update({
                'type': 'ConditionBoolClipData',
                'unknown_04': u32(b, p + 0x04),
                'unknown_04_comment': 'UNKNOWN: zero in all 9 observed type-7 records.',
                'pair_count': cnt,
                'updater_type': u32(b, p + 0x0c),
                'change_animation_mid_play': bool(u32(b, p + 0x10)),
                'condition_pairs': pairs,
                'condition_pair_comment': (
                    'CONFIRMED: legacy false/true pairs map to modern false/true clip names. '
                    'All observed pairs use raw 0 and 1.'
                ),
            })

        elif typ == 8:
            # ConditionFloatClipData.
            cnt = u32(b, p + 0x08)
            pairs = []
            for k in range(cnt):
                q = p + 0x14 + k*16
                pairs.append({
                    'clip_index': u32(b, q),
                    'value': f32(b, q + 0x04),
                    'hold_animation_to_higher': f32(b, q + 0x08),
                    'unknown_0c': u32(b, q + 0x0c),
                    'unknown_0c_comment': (
                        'UNKNOWN: zero in all 102 ConditionFloat pairs observed in the 4.21 corpus.'
                    ),
                })
            rec.update({
                'type': 'ConditionFloatClipData',
                'unknown_04': u32(b, p + 0x04),
                'unknown_04_comment': 'UNKNOWN: observed as zero in the 4.21 corpus; semantic meaning not proven.',
                'pair_count': cnt,
                'updater_type': u32(b, p + 0x0c),
                'change_animation_mid_play': bool(u32(b, p + 0x10)),
                'condition_pairs': pairs,
                'hold_animation_to_higher_comment': (
                    'CONFIRMED: +0x08 in each pair = mHoldAnimationToHigher. '
                    'All 13 non-zero 2.0f occurrences match 8.19 SRU graphs.'
                ),
            })

        else:
            rec.update({
                'type': f'UnknownType{typ}',
                'payload_hex': b[p:off+size].hex(),
                'type_comment': 'No semantic mapping exists for this type ID in the current evidence set.',
            })

        clips.append(rec)

    # Resolve clip indices into names after all clips exist.
    for rec in clips:
        if rec.get('type') in ('SequencerClipData', 'ParallelClipData'):
            rec['child_names'] = [clips[k]['name'] if 0 <= k < len(clips) else None for k in rec['children']]
        for key in ('selector_pairs', 'parametric_pairs', 'condition_pairs'):
            if key in rec:
                for pair in rec[key]:
                    idx = pair['clip_index']
                    pair['clip_name'] = clips[idx]['name'] if 0 <= idx < len(clips) else None
        if rec.get('event_bundle_index') is not None:
            eb = event_bundles[rec['event_bundle_index']]
            rec['event_bundle_clip_name'] = eb['clip_name']
            rec['event_bundle_name_matches'] = eb['clip_name'].lower() == rec['name'].lower() if eb['clip_name'] else None

    # Resolve blend/transition indices into names and modern hash keys.
    for z in time_blends:
        s = z['source_index']; d = z['destination_index']
        z['source_name'] = clips[s]['name'] if 0 <= s < len(clips) else None
        z['destination_name'] = clips[d]['name'] if 0 <= d < len(clips) else None
        if z['source_name'] is not None and z['destination_name'] is not None:
            sh = fnv1a_lower(z['source_name']); dh = fnv1a_lower(z['destination_name'])
            z['modern_u64_key'] = (sh << 32) | dh
            z['modern_u64_key_hex'] = f'0x{z["modern_u64_key"]:016x}'

    for group in transition_groups:
        s = group['source_index']
        group['source_name'] = clips[s]['name'] if 0 <= s < len(clips) else None
        for pair in group['pairs']:
            d = pair['destination_index']; t = pair['transition_clip_index']
            pair['destination_name'] = clips[d]['name'] if 0 <= d < len(clips) else None
            pair['transition_clip_name'] = clips[t]['name'] if 0 <= t < len(clips) else None
            if group['source_name'] and pair['destination_name']:
                sh = fnv1a_lower(group['source_name']); dh = fnv1a_lower(pair['destination_name'])
                pair['modern_u64_key_hex'] = f'0x{((sh << 32) | dh):016x}'

    # Header +0x3C association is exact but its literal meaning is not.
    timeblend_meta = u32(b, 0x3c)

    return {
        'file': str(path),
        'format_evidence': FORMAT_EVIDENCE,
        'header': {
            'magic': MAGIC.decode(),
            'version': u32(b, 0x08),

            'unknown_0c': u32(b, 0x0c),
            'unknown_0c_comment': (
                'UNKNOWN: 0 in all 788 patch-4.21 BLNDs. No variation -> cannot correlate to BIN semantics.'
            ),
            'unknown_10': f'0x{u32(b, 0x10):08x}',
            'unknown_10_comment': (
                'UNKNOWN: 0x5A40C9DD in all 788 patch-4.21 BLNDs. It may be a class/version/runtime tag, '
                'but that is only a guess; constant value prevents correlation.'
            ),
            'unknown_14': u32(b, 0x14),
            'unknown_14_comment': (
                'UNKNOWN: 0 in all 788 patch-4.21 BLNDs. Could be reserved or obsolete runtime metadata.'
            ),

            'clip_count': clip_count,
            'time_blend_count': time_blend_count,
            'transition_source_group_count': transition_source_group_count,
            'transition_source_group_count_comment': (
                'CONFIRMED: number of source groups in the legacy TransitionClipBlendData table.'
            ),
            'track_count': track_count,
            'resource_count': resource_count,
            'mask_count': mask_count,
            'event_bundle_count': event_bundle_count,

            'use_cascade_blend': bool(u32(b, 0x34)),
            'use_cascade_blend_raw': u32(b, 0x34),
            'cascade_blend_value': f32(b, 0x38),
            'cascade_blend_comment': (
                'CONFIRMED with VelKoz old Base/Skin01 vs modern 8.19: +0x34=mUseCascadeBlend, +0x38=mCascadeBlendValue.'
            ),

            'time_blend_presence_metadata_3c': timeblend_meta,
            'time_blend_presence_metadata_3c_comment': (
                'CONFIRMED ASSOCIATION, exact semantic name UNKNOWN: across all 788 BLNDs, '
                '700 files with time_blend_count>0 have value 48; 88 files with time_blend_count=0 have value 0; '
                'zero exceptions. It is NOT the serialized TimeBlend entry size (entries are 16 bytes). '
                'Guess: runtime/object-size or subsystem metadata associated with a populated TimeBlend table.'
            ),

            'unknown_68': u32(b, 0x68),
            'unknown_68_comment': (
                'UNKNOWN: 0 in the patch-4.21 corpus evidence checked; no semantic mapping proven.'
            ),

            'resource_count_2': resource_count_2,
            'resource_count_2_comment': (
                'STRUCTURALLY OBSERVED duplicate resource count. Exact original field purpose/name not proven.'
            ),
            'skeleton_hash': f'0x{skeleton_hash:08x}',
            'skeleton_path': skeleton,
            'skeleton_hash_verified': skeleton is not None and skeleton_hash == fnv1a_lower(skeleton),

            'offsets': {
                'transition_table': transition_base,
                'transition_table_comment': 'CONFIRMED target of header +0x40 when transition groups exist.',
                'track_table': track_base,
                'clip_pointer_table': clip_ptr_base,
                'mask_pointer_table': mask_ptr_base,
                'event_pointer_table': event_ptr_base,
                'resource_runtime_table': resource_runtime_base,
                'resource_runtime_table_comment': (
                    'UNKNOWN exact semantics: table location/count relationship is parsed, but runtime purpose is not proven.'
                ),
                'resource_table': resource_table,
                'skeleton_string': skeleton_off,
            },
        },
        'tracks': tracks,
        'clips': clips,
        'masks': masks,
        'event_bundles': event_bundles,
        'resources': resources,
        'resource_runtime_slots': resource_runtime_slots,
        'resource_runtime_slots_comment': 'UNKNOWN exact runtime meaning; retained raw.',
        'time_blends': time_blends,
        'transition_groups': transition_groups,
        'transition_pair_count_total': len(transition_pairs_flat),
    }



# ---------------------------------------------------------------------------
# Human-readable .py / RitoBin-like output
# ---------------------------------------------------------------------------

def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _scalar_type(value, key=None):
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, float):
        return "f32"
    if isinstance(value, int):
        if value < 0:
            return "i32"
        return "u64" if value > 0xffffffff else "u32"
    if isinstance(value, str):
        if key and ("hash" in key.lower()) and value.startswith("0x"):
            return "hash"
        return "string"
    if value is None:
        return "null"
    return "unknown"


def _scalar(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        # Hash strings remain quoted because some are informational/verified text,
        # not necessarily native serialized hash fields.
        return _quote(value)
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _comment_is_confirmed_only(comment) -> bool:
    text = str(comment).strip()
    upper = text.upper()

    unresolved_markers = (
        "UNKNOWN",
        "UNRESOLVED",
        "NOT PROVEN",
        "NO SEMANTIC",
        "NO INDEPENDENT",
        "EXACT ORIGINAL",
    )

    if "CONFIRMED" in upper and not any(marker in upper for marker in unresolved_markers):
        return True

    return False


def _all_supported_guesses(comment):
    """
    Return every interpretation that is plausibly supported by the field's
    position, structure, observed values, or surrounding subsystem.

    This deliberately avoids adding possibilities that have no concrete
    structural basis.
    """
    text = str(comment).strip()
    upper = text.upper()

    # Explicitly embedded guesses first.
    explicit = []
    for m in re.finditer(
        r"\bGuesses?\s*:\s*(.+?)(?=(?:\.\s+[A-Z#]|\n|$))",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        g = " ".join(m.group(1).split()).strip(" .")
        if g:
            explicit.append(g)

    guesses = []

    def add(*items):
        for item in items:
            if item and item not in guesses:
                guesses.append(item)

    for item in explicit:
        add(item)

    # Header constants / fields.
    if "0X5A40C9DD" in upper:
        add(
            "class/type hash or fixed type tag",
            "serialization schema/format identifier",
            "runtime type-registration identifier",
        )

    if "PATCH-4.21 BLNDS" in upper and "0 IN ALL 788" in upper:
        add(
            "reserved header field",
            "global flags/options field whose default is zero",
            "obsolete/runtime-only metadata field",
        )

    if "COULD BE RESERVED OR OBSOLETE RUNTIME METADATA" in upper:
        add(
            "reserved header field",
            "global feature flags/options",
            "obsolete runtime metadata",
        )

    if "PATCH-4.21 CORPUS EVIDENCE CHECKED" in upper:
        add(
            "reserved trailing header field",
            "optional zero-valued offset/pointer slot",
            "runtime/sentinel metadata",
        )

    # TimeBlend.
    if "TIMEBLEND RECORD" in upper or "TIMEBLEND RECORDS" in upper:
        add(
            "reserved TimeBlend field",
            "TimeBlend flags/options",
            "additional runtime blend parameter",
        )

    if "CONFIRMED ASSOCIATION" in upper and "TIMEBLEND" in upper:
        add(
            "TimeBlend runtime object size",
            "TimeBlend allocation/structure stride",
            "metadata constant enabling the TimeBlend subsystem",
        )

    # Event headers / flags.
    if "STRUCTURALLY PRESENT" in upper and "EVENT" not in upper:
        add(
            "reserved record field",
            "runtime bookkeeping metadata",
            "type/class-specific metadata",
        )

    if "EVENT-BUNDLE METADATA" in upper:
        add(
            "reserved event-bundle header field",
            "event-bundle flags/options",
            "runtime bookkeeping/index metadata",
        )

    if "EVENT_FLAGS" in upper or "+0X08" in upper and (
        "FADEEVENTDATA" in upper
        or "JOINTSNAPEVENTDATA" in upper
        or "ENABLELOOKATEVENTDATA" in upper
        or "COMMON BIT LAYOUT" in upper
    ):
        add(
            "common event flags field",
            "class-specific event flags/options",
            "reserved event metadata",
        )

    # Mask records.
    if "435 MASKS" in upper and "PAIR" in upper:
        add(
            "secondary/inverse joint remap table",
            "per-bone auxiliary flags/metadata",
            "reserved per-bone pair data",
        )

    if "STRUCTURALLY IDENTIFIED" in upper and "MASK" not in upper:
        add(
            "record type/tag metadata",
            "record flags/options",
            "reserved/runtime metadata",
        )

    # Clip payload unknowns.
    if "TYPE-2" in upper or "SELECTOR" in upper:
        add(
            "SelectorClipData-specific flags/options",
            "reserved clip payload field",
            "runtime metadata",
        )

    if "TYPE-7" in upper:
        add(
            "ConditionBoolClipData-specific flags/options",
            "reserved clip payload field",
            "runtime metadata",
        )

    if "CONDITIONFLOAT PAIRS" in upper:
        add(
            "additional ConditionFloat threshold/hold option",
            "ConditionFloat pair flags/options",
            "reserved pair field",
        )

    if "OBSERVED AS ZERO" in upper and "SEMANTIC MEANING NOT PROVEN" in upper:
        add(
            "class-specific flags/options",
            "reserved clip payload field",
            "runtime metadata",
        )

    if "NO INDEPENDENT SEMANTIC MAPPING PROVEN" in upper:
        add(
            "class-specific flags/options",
            "reserved clip payload field",
            "runtime metadata",
        )

    if "TRAILING ATOMIC FIELDS" in upper:
        add(
            "AtomicClipData runtime/synchronization metadata",
            "cached lookup/hash metadata",
            "clip-specific tuning/options",
            "reserved fields",
        )

    # Resource runtime table/slots.
    if "RESOURCE" in upper and "RUNTIME" in upper:
        add(
            "runtime resource handle/index table",
            "resource cache/loader slots",
            "resource bookkeeping metadata",
        )

    # Generic fallback: only structural possibilities.
    if not guesses:
        if "HASH" in upper or "TAG" in upper or "VERSION" in upper:
            add(
                "class/type hash or tag",
                "schema/version identifier",
                "runtime registration identifier",
            )
        elif "FLAGS" in upper:
            add(
                "flags/options field",
                "reserved field",
                "runtime metadata",
            )
        else:
            add(
                "reserved field",
                "runtime metadata",
            )

    return guesses


def _is_strong_evidence(comment):
    upper = str(comment).upper()

    strong_markers = (
        "CONFIRMED ASSOCIATION",
        "ZERO EXCEPTIONS",
        "EXACT ASSOCIATION",
        "STRUCTURALLY OBSERVED DUPLICATE",
    )

    return any(marker in upper for marker in strong_markers)


def _comment_lines(comment, indent):
    if _comment_is_confirmed_only(comment):
        return []

    prefix = " " * indent + "# "
    guesses = _all_supported_guesses(comment)

    joined_guesses = " - ".join(guesses)

    if _is_strong_evidence(comment):
        return [
            prefix + "UNKNOWN: strong evidence",
            prefix + "likely: " + joined_guesses,
        ]

    return [
        prefix + "UNKNOWN: no strong enough evidence",
        prefix + "might be: " + joined_guesses,
    ]


def _object_type(obj, fallback="embed"):
    if isinstance(obj, dict):
        t = obj.get("type")
        if isinstance(t, str) and t:
            return t
    return fallback


def _render_dict_body(obj, indent, skip_keys=None):
    skip_keys = set(skip_keys or ())
    lines = []
    consumed_comments = set()

    keys = list(obj.keys())
    for key in keys:
        if key in skip_keys or key in consumed_comments:
            continue

        # Comment-only pseudo fields become actual # comments instead of data.
        if key.endswith("_comment"):
            lines.extend(_comment_lines(obj[key], indent))
            continue

        value = obj[key]

        if isinstance(value, dict):
            obj_type = _object_type(value, "embed")
            lines.append(" " * indent + f"{key}: {obj_type} = {{")
            lines.extend(_render_dict_body(value, indent + 4, skip_keys={"type"}))
            lines.append(" " * indent + "}")
        elif isinstance(value, list):
            # Lists of typed records are rendered using the modern text style.
            if value and all(isinstance(x, dict) for x in value):
                lines.append(" " * indent + f"{key}: list[embed] = {{")
                for item in value:
                    item_type = _object_type(item, "embed")
                    lines.append(" " * (indent + 4) + f"{item_type} {{")
                    lines.extend(_render_dict_body(item, indent + 8, skip_keys={"type"}))
                    lines.append(" " * (indent + 4) + "}")
                lines.append(" " * indent + "}")
            elif value:
                lines.append(" " * indent + f"{key}: list[{_scalar_type(value[0], key)}] = {{")
                for item in value:
                    lines.append(" " * (indent + 4) + _scalar(item))
                lines.append(" " * indent + "}")
            else:
                lines.append(" " * indent + f"{key}: list[unknown] = {{}}")
        else:
            lines.append(
                " " * indent
                + f"{key}: {_scalar_type(value, key)} = {_scalar(value)}"
            )

        # Attach the direct evidence/uncertainty note immediately after the field.
        direct_comment = key + "_comment"
        if direct_comment in obj:
            lines.extend(_comment_lines(obj[direct_comment], indent))
            consumed_comments.add(direct_comment)

    return lines


def render_blnd_py(obj):
    """
    Render a decoded BLND as RitoBin-like human-readable text using a .py extension.

    This intentionally mirrors the visual style of ritobin2txt output:
      name: type = value
      ClassName { ... }
      # evidence / uncertainty comments

    It is a translation/debug representation, not executable Python source.
    """
    lines = [
        "#BLND_text",
        "# Legacy r3d2blnd -> human-readable translation",
        "# Legacy evidence corpus: 788 BLND files from patch 4.21",
        "# Modern semantic comparison: patch 8.19 BIN/PY",
        "# Confirmed fields have no evidence comments.",
        "# Unknown fields use concise UNKNOWN/guesses comments; strong-evidence unresolved fields use a two-line UNKNOWN marker.",
        "",
        'type: string = "BLND"',
        f'file: string = {_quote(obj.get("file", ""))}',
        "",
    ]

    header = obj.get("header", {})
    lines.append("header: LegacyBlndHeader = {")
    lines.extend(_render_dict_body(header, 4))
    lines.append("}")
    lines.append("")

    # Track map
    lines.append("mTrackDataList: list[embed] = {")
    for item in obj.get("tracks", []):
        lines.append("    TrackData {")
        lines.extend(_render_dict_body(item, 8))
        lines.append("    }")
    lines.append("}")
    lines.append("")

    # Clip map, keyed by readable clip name like modern BIN dumps.
    lines.append("mClipDataMap: map[string,pointer] = {")
    for item in obj.get("clips", []):
        name = item.get("name")
        cls = item.get("type", "UnknownClipData")
        lines.append(f"    {_quote(name or '')} = {cls} {{")
        lines.extend(_render_dict_body(item, 8, skip_keys={"name", "type"}))
        lines.append("    }")
    lines.append("}")
    lines.append("")

    lines.append("mMaskDataList: list[embed] = {")
    for item in obj.get("masks", []):
        lines.append("    MaskData {")
        lines.extend(_render_dict_body(item, 8))
        lines.append("    }")
    lines.append("}")
    lines.append("")

    lines.append("mEventBundleList: list[embed] = {")
    for item in obj.get("event_bundles", []):
        lines.append("    EventBundle {")
        lines.extend(_render_dict_body(item, 8))
        lines.append("    }")
    lines.append("}")
    lines.append("")

    lines.append("mAnimationResourceList: list[embed] = {")
    for item in obj.get("resources", []):
        lines.append("    AnimationResourceData {")
        lines.extend(_render_dict_body(item, 8))
        lines.append("    }")
    lines.append("}")
    lines.append("")

    # Runtime slots are intentionally retained because their semantics remain unknown.
    lines.append("resource_runtime_slots: list[u32] = {")
    for item in obj.get("resource_runtime_slots", []):
        lines.append(f"    {item}")
    lines.append("}")
    if obj.get("resource_runtime_slots_comment"):
        lines.extend(_comment_lines(obj["resource_runtime_slots_comment"], 0))
    lines.append("")

    lines.append("mTimeBlendDataList: list[embed] = {")
    for item in obj.get("time_blends", []):
        lines.append("    TimeBlendData {")
        lines.extend(_render_dict_body(item, 8))
        lines.append("    }")
    lines.append("}")
    lines.append("")

    lines.append("mTransitionSourceGroupList: list[embed] = {")
    for item in obj.get("transition_groups", []):
        lines.append("    TransitionSourceGroup {")
        lines.extend(_render_dict_body(item, 8))
        lines.append("    }")
    lines.append("}")
    lines.append("")

    lines.append(
        f"transition_pair_count_total: u32 = {obj.get('transition_pair_count_total', 0)}"
    )

    return "\n".join(lines) + "\n"



# ---------------------------------------------------------------------------
# JSON export
# ---------------------------------------------------------------------------

def _nest_clip_related_data(data):
    """
    Put each animation resource and event bundle beside its owning clip.

    Records are moved, not reduced: their indices, hashes, offsets, lookup
    tables, unknown values, and nested event records remain intact.
    Unreferenced records stay in explicit fallback arrays.
    """
    resources = data.pop("resources", [])
    bundles = data.pop("event_bundles", [])

    resources_by_index = {
        record.get("index"): record
        for record in resources
        if record.get("index") is not None
    }
    bundles_by_index = {
        record.get("index"): record
        for record in bundles
        if record.get("index") is not None
    }

    used_resources = set()
    used_bundles = set()

    for clip in data.get("clips", []):
        resource_index = clip.get("resource_index")
        resource = resources_by_index.get(resource_index)
        if resource is not None:
            used_resources.add(resource_index)
            if resource.get("path") and not clip.get("animation_path"):
                clip["animation_path"] = resource["path"]
            clip["animation_resource"] = resource

        bundle_index = clip.get("event_bundle_index")
        bundle = bundles_by_index.get(bundle_index)
        if bundle is not None:
            used_bundles.add(bundle_index)
            clip.setdefault("event_bundles", []).append(bundle)

        # Keep event bundles as the final property for each clip.
        if "event_bundles" in clip:
            clip["event_bundles"] = clip.pop("event_bundles")

    unreferenced = [
        record for record in resources
        if record.get("index") not in used_resources
    ]
    unattached = [
        record for record in bundles
        if record.get("index") not in used_bundles
    ]

    if unreferenced:
        data["unreferenced_resources"] = unreferenced
    if unattached:
        data["unattached_event_bundles"] = unattached


def _shortest_f32(value):
    """
    Produce the shortest decimal that round-trips to the same IEEE-754 f32.

    Seven significant digits are sufficient for most values. Eight or nine
    are tried only when needed to preserve the original f32 bit pattern.
    """
    original = struct.pack("<f", value)

    for precision in (7, 8, 9):
        candidate = float(format(value, f".{precision}g"))
        if struct.pack("<f", candidate) == original:
            if candidate.is_integer():
                integer = int(candidate)
                if struct.pack("<f", float(integer)) == original:
                    return integer
            return candidate

    return value


def _prepare_json_values(value, debug=False):
    """
    Clean annotation strings and f32 display values in place.

    Normal exports remove only explanatory *_comment strings. Debug exports
    retain them and preserve the original Python float values. Mutating the
    decoded structure avoids allocating a second copy of large BLND exports.
    """
    if isinstance(value, dict):
        for key in tuple(value):
            if not debug and key.endswith("_comment"):
                del value[key]
            else:
                value[key] = _prepare_json_values(value[key], debug)
        return value

    if isinstance(value, list):
        for index, item in enumerate(value):
            value[index] = _prepare_json_values(item, debug)
        return value

    if not debug and isinstance(value, float):
        return _shortest_f32(value)

    return value


def prepare_json_export(parsed, debug=False):
    """
    Prepare a JSON export without discarding parsed data.

    All parsed values—including unknown numeric values, zeros, indices,
    offsets, hashes, lookup tables, and runtime arrays—are retained. Only
    explanatory *_comment fields are omitted in normal mode. The input is
    updated in place for lower memory use and faster export.
    """
    _nest_clip_related_data(parsed)
    parsed.setdefault("format", "r3d2blnd")
    parsed.setdefault("schema_version", 1)
    return _prepare_json_values(parsed, debug=debug)


def write_json(path, obj):
    """Encode the JSON once, then write a single UTF-8 buffer."""
    rendered = json.dumps(
        obj,
        indent=4,
        ensure_ascii=False,
        separators=(",", ": "),
    )
    Path(path).write_text(rendered + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(
        description="Decode legacy Riot r3d2blnd animation blend graphs to structured JSON"
    )
    ap.add_argument("file", nargs="+")
    ap.add_argument(
        "-o", "--output",
        help="Explicit output path (one input only). Without -o, output is created next to each input."
    )
    ap.add_argument(
        "--format",
        choices=("json", "py"),
        default="json",
        help="json = clean structured export (default); py = legacy RitoBin-like text"
    )
    ap.add_argument(
        "--debug",
        action="store_true",
        help="Keep explanatory *_comment fields and original f32 precision",
    )
    args = ap.parse_args()

    if args.output and len(args.file) != 1:
        ap.error("--output accepts one input")

    if args.debug and args.format != "json":
        ap.error("--debug is only available with --format json")

    for file_name in args.file:
        input_path = Path(file_name)
        obj = parse_blnd(input_path)

        if args.format == "json":
            output_path = Path(args.output) if args.output else Path(str(input_path) + ".json")
            write_json(output_path, prepare_json_export(obj, debug=args.debug))
        else:
            output_path = Path(args.output) if args.output else input_path.with_suffix(".py")
            output_path.write_text(render_blnd_py(obj), encoding="utf-8")

        print(f"[OK] {input_path}")
        print(f"     -> {output_path}")


if __name__ == "__main__":
    main()
