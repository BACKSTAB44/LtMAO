from .stream import BytesStream
from enum import Enum

class BNKHelper:
    @staticmethod
    def read_varint(bs):
        """Read Wwise's 7-bit, most-significant-group-first variable integer."""
        value = 0
        groups = 0
        while True:
            byte, = bs.read_u8()
            value = (value << 7) | (byte & 0x7F)
            groups += 1
            if not byte & 0x80:
                return value
            if groups >= 10:
                raise ValueError("BNK: Invalid variable-length integer.")

    @staticmethod
    def skip_fx(bs, bkhd_version):
        # CAkParameterNode::SetInitialFxParams
        bs.pad(1)  # bIsOverrideParentFX
        fx_count, = bs.read_u8()
        if fx_count:
            bs.pad(1)  # bitsFXBypass
            # Index (1), FX ID (4), share-set/render flags (2) through v145.
            bs.pad(fx_count * (7 if bkhd_version <= 145 else 6))

        # CAkParameterNode::SetInitialMetadataParams (v137+)
        if bkhd_version > 136:
            bs.pad(1)  # bIsOverrideParentMetadata
            metadata_count, = bs.read_u8()
            bs.pad(metadata_count * 6)  # index, FX ID, share-set flag

    @staticmethod
    def skip_init_params(bs, bkhd_version=145):
        """Skip the versioned CAkParameterNode initial property bundles."""
        if bkhd_version <= 56:
            bs.pad(48)  # twelve four-byte base properties
            if bkhd_version <= 52:
                bs.pad(4)  # ulStateGroupID
            return

        prop_count, = bs.read_u8()
        bs.pad(prop_count * 5)  # property ID + value
        ranged_count, = bs.read_u8()
        bs.pad(ranged_count * 9)  # property ID + min/max values

    @staticmethod
    def skip_pos_params(bs, bkhd_version):
        """Skip CAkParameterNodeBase positioning parameters for Wwise 26+."""
        pos_bits, = bs.read_u8()
        has_positioning = bool(pos_bits & 1)
        has_3d = False

        if has_positioning:
            if bkhd_version <= 72:
                has_3d, = bs.read_b()
                if not has_3d:
                    bs.pad(1)  # bIsPannerEnabled
            elif bkhd_version <= 89:
                has_2d, has_3d = bs.read_b(2)
                if has_2d:
                    bs.pad(1)  # bPositioningEnablePanner
            elif bkhd_version <= 122:
                has_3d = bool((pos_bits >> 3) & 1)
            elif bkhd_version <= 129:
                has_3d = bool((pos_bits >> 4) & 1)
            else:
                has_3d = bool((pos_bits >> 1) & 1)

            if bkhd_version <= 56:
                bs.pad(12)  # BaseGenParams

        if not (has_positioning and has_3d):
            return

        if bkhd_version <= 89:
            e_type, = bs.read_u32()
            bs.pad(5)  # attenuation ID + bIsSpatialized

            if bkhd_version <= 72:
                has_automation = e_type == 2
                has_dynamic = e_type == 3
            else:
                e_type &= 3
                has_automation = e_type != 1
                has_dynamic = not has_automation
        else:
            bits_3d, = bs.read_u8()
            if bkhd_version <= 129:
                bs.pad(4)  # attenuation ID

            if bkhd_version <= 122:
                position_type = bits_3d & 3
                has_automation = position_type != 1
            elif bkhd_version <= 126:
                position_type = (bits_3d >> 4) & 1
                has_automation = position_type != 1
            elif bkhd_version <= 129:
                position_type = (bits_3d >> 6) & 1
                has_automation = position_type != 1
            else:
                position_type = (pos_bits >> 5) & 3
                has_automation = position_type != 0
            has_dynamic = False

        if has_dynamic:
            bs.pad(1)

        if has_automation:
            if bkhd_version <= 89:
                # ePathMode, bIsLooping, TransitionTime, bFollowOrientation (v37+)
                bs.pad(9 if bkhd_version <= 36 else 10)
            else:
                # ePathMode and TransitionTime
                bs.pad(5)

            vertex_count, = bs.read_u32()
            bs.pad(vertex_count * 16)
            playlist_count, = bs.read_u32()
            bs.pad(playlist_count * 20)

    @staticmethod
    def skip_aux(bs, bkhd_version):
        # CAkParameterNodeBase::SetAuxParams is absent through v65.
        if bkhd_version <= 65:
            return

        if bkhd_version <= 89:
            flags = bs.read_u8(4)
            has_aux = bool(flags[3])
        else:
            flags, = bs.read_u8()
            has_aux = bool((flags >> 3) & 1)

        if has_aux:
            bs.pad(16)  # four auxiliary bus IDs

        if bkhd_version > 134:
            bs.pad(4)  # reflections auxiliary bus ID

    @staticmethod
    def skip_adv_settings(bs, bkhd_version):
        # CAkParameterNode::SetAdvSettingsParams
        if bkhd_version <= 36:
            bs.pad(13)
        elif bkhd_version <= 53:
            bs.pad(7)
        elif bkhd_version <= 72:
            bs.pad(9)
        elif bkhd_version <= 89:
            bs.pad(13)
        else:
            bs.pad(6)

    @staticmethod
    def skip_state_groups(bs, bkhd_version):
        """Skip the versioned StateChunk embedded in parameter nodes."""
        if bkhd_version <= 52:
            if bkhd_version <= 36:
                bs.pad(4)  # eStateSyncType
                state_count, = bs.read_u32()
            else:
                bs.pad(1)  # eStateSyncType
                state_count, = bs.read_u16()
            bs.pad(state_count * 9)  # state ID, custom flag, state instance ID
            return

        if bkhd_version <= 122:
            group_count, = bs.read_u32()
            for _ in range(group_count):
                bs.pad(5)  # group ID + sync type
                state_count, = bs.read_u16()
                bs.pad(state_count * 8)  # state ID + state instance ID
            return

        property_count = BNKHelper.read_varint(bs)
        for _ in range(property_count):
            BNKHelper.read_varint(bs)  # PropertyId
            bs.pad(1)  # accumulation type
            if bkhd_version > 126:
                bs.pad(1)  # inDb

        group_count = BNKHelper.read_varint(bs)
        for _ in range(group_count):
            bs.pad(4)  # state group ID
            if bkhd_version > 154:
                bs.pad(4)  # group usage ID
            bs.pad(1)  # sync type
            state_count = BNKHelper.read_varint(bs)
            if bkhd_version <= 145:
                bs.pad(state_count * 8)  # state ID + state instance ID
            else:
                for _ in range(state_count):
                    bs.pad(4)  # state ID
                    prop_count, = bs.read_u16()
                    bs.pad(prop_count * 6)  # property IDs + values

    @staticmethod
    def skip_rtpc(bs, bkhd_version):
        # SetInitialRTPC_CAkParameterNodeBase_
        if bkhd_version <= 36:
            rtpc_count, = bs.read_u32()
        else:
            rtpc_count, = bs.read_u16()

        for _ in range(rtpc_count):
            if bkhd_version <= 36:
                bs.pad(4)  # FXID
            elif bkhd_version <= 48:
                bs.pad(5)  # FXID + rendered flag

            bs.pad(4)  # RTPCID

            if bkhd_version <= 89:
                bs.pad(4)  # ParamID
            elif bkhd_version <= 113:
                bs.pad(1)  # ParamID
            else:
                BNKHelper.read_varint(bs)  # ParamID

            bs.pad(4)  # rtpcCurveID
            bs.pad(4 if bkhd_version <= 36 else 1)  # eScaling
            if bkhd_version <= 36:
                point_count, = bs.read_u32()
            else:
                point_count, = bs.read_u16()
            bs.pad(point_count * 12)

    @staticmethod
    def skip_base_params(bs, bkhd_version, has_feedback=False):
        BNKHelper.skip_fx(bs, bkhd_version)

        if 89 < bkhd_version <= 145:
            bs.pad(1)  # bOverrideAttachmentParams

        bus_id, parent_id = bs.read_u32(2)

        if bkhd_version <= 56:
            bs.pad(4)  # priority and distance fields
        elif bkhd_version <= 89:
            bs.pad(2)  # priority override flags
        else:
            bs.pad(1)  # priority bit vector

        BNKHelper.skip_init_params(bs, bkhd_version)
        BNKHelper.skip_pos_params(bs, bkhd_version)
        BNKHelper.skip_aux(bs, bkhd_version)
        BNKHelper.skip_adv_settings(bs, bkhd_version)
        BNKHelper.skip_state_groups(bs, bkhd_version)
        BNKHelper.skip_rtpc(bs, bkhd_version)

        if bkhd_version <= 126 and has_feedback:
            # The game-bank feedback flag adds BusId. Older v56 banks may
            # include extra feedback parameters when the ID is nonzero.
            feedback_bus_id, = bs.read_u32()
            if bkhd_version <= 56 and feedback_bus_id:
                bs.pad(24)

        return parent_id, bus_id

    @staticmethod
    def skip_ranseq_initial_values(bs, bkhd_version):
        # Loop count and (v73+) loop-count modifiers.
        bs.pad(2)
        if bkhd_version > 72:
            bs.pad(4)

        # Transition time and modifiers (three 32-bit values).
        bs.pad(12)
        bs.pad(2)  # avoid repeat count
        bs.pad(3)  # transition, random and container modes
        bs.pad(5 if bkhd_version <= 89 else 1)  # legacy flags or bit vector

    @staticmethod
    def read_u32_array(bs, count, object_end, object_id, field_name):
        available = max(0, object_end - bs.tell())
        if count > available // 4:
            raise ValueError(
                f"BNK: Invalid {field_name} count {count} in HIRC object "
                f"{object_id}; only {available} bytes remain in the object."
            )
        return bs.read_u32(count)

    @staticmethod
    def skip_clip_automation(bs):
        for _ in range(bs.read_u32()[0]):
            bs.pad(8)
            bs.pad(12 * bs.read_u32()[0])


class BNKObjectType(Enum):
    Settings = 1
    Sound = 2
    Action = 3
    Event = 4
    RandomOrSequenceContainer = 5
    SwitchContainer = 6
    ActorMixer = 7
    AudioBus = 8
    BlendContainer = 9
    MusicSegment = 10
    MusicTrack = 11
    MusicSwitchContainer = 12
    MusicPlaylistContainer = 13
    Attenuation = 14
    DialogueEvent = 15
    MotionBus = 16
    MotionFX = 17
    Effect = 18
    AuxiliaryBus = 19
    Unknown20 = 20
    Unknown21 = 21
    Unknown22 = 22

    def __json__(self):
        return self.name


class BNKObjectData:
    def __init__(self):
        pass

    def __json__(self):
        return vars(self)


class BNKObject:
    # hirc
    __slots__ = (
        'id', 'type', 'size', 'data'
    )

    def __init__(self, id=None, type=None, size=None, data=None):
        self.id = id
        self.type = type
        self.size = size
        self.data = data

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}


class BNKWem:
    # didx
    __slots__ = (
        'id', 'offset', 'size'
    )

    def __init__(self, id=None, offset=None, size=None):
        self.id = id
        self.offset = offset
        self.size = size

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}


class BNKSectionData:
    def __init__(self):
        pass

    def __json__(self):
        return vars(self)


class BNKSection:
    __slots__ = (
        'signature', 'size', 'data'
    )

    def __init__(self, signature=None, size=None, data=None):
        self.signature = signature
        self.size = size
        self.data = data

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}


class BNK:
    __slots__ = ('bkhd', 'didx', 'data', 'hirc', 'unknown_sections')

    def __init__(self, bkhd=None, didx=None, data=None, hirc=None, unknown_sections=None):
        self.bkhd = bkhd
        self.didx = didx
        self.data = data
        self.hirc = hirc
        self.unknown_sections = unknown_sections

    def __json__(self):
        return {key: getattr(self, key) for key in self.__slots__}

    def read(self, path, raw=False):
        with BytesStream.reader(path, raw) as bs:
            self.unknown_sections = []
            while bs.tell() < bs.end():
                section = BNKSection()
                section.signature, = bs.read_s(4)
                section.size, = bs.read_u32()
                section_start = bs.tell()
                section_end = section_start + section.size
                if section_end > bs.end():
                    raise ValueError(
                        f"BNK: Section {section.signature!r} extends beyond the file."
                    )

                section.data = BNKSectionData()
                if section.signature == 'BKHD':
                    if section.size < 8:
                        raise ValueError("BNK: BKHD section is too small.")
                    self.bkhd = bkhd = section.data
                    bkhd.version, bkhd.id = bs.read_u32(2)
                    bkhd.unk = bs.read(section.size - 8)

                elif section.signature == 'DIDX':
                    if section.size % 12:
                        raise ValueError("BNK: DIDX size is not divisible by 12.")
                    self.didx = didx = section.data
                    wem_count = section.size // 12
                    didx.wems = []
                    for _ in range(wem_count):
                        wem = BNKWem()
                        wem.id, wem.offset, wem.size = bs.read_u32(3)
                        didx.wems.append(wem)

                elif section.signature == 'DATA':
                    self.data = data = section.data
                    data.start_offset = bs.tell()
                    bs.pad(section.size)

                elif section.signature == 'HIRC':
                    if section.size < 4:
                        raise ValueError("BNK: HIRC section is too small.")

                    self.hirc = hirc = section.data
                    object_count, = bs.read_u32()
                    if object_count > (section.size - 4) // 9:
                        raise ValueError(
                            f"BNK: Invalid HIRC object count {object_count}."
                        )

                    version = self.bkhd.version if self.bkhd is not None else 0
                    has_feedback = False
                    if version <= 126 and self.bkhd is not None:
                        bkhd_unk = getattr(self.bkhd, 'unk', b'')
                        if len(bkhd_unk) >= 16:
                            has_feedback = bool(
                                int.from_bytes(bkhd_unk[12:16], 'little') & 1
                            )

                    hirc.objects = []
                    for _ in range(object_count):
                        obj = BNKObject()
                        type_value, = bs.read_u8()
                        try:
                            obj.type = BNKObjectType(type_value)
                        except ValueError:
                            # Unknown Wwise object types are still preserved as
                            # opaque HIRC records for file_inspector.
                            obj.type = type_value

                        obj.size, obj.id = bs.read_u32(2)
                        if obj.size < 4:
                            raise ValueError(
                                f"BNK: HIRC object {obj.id} has invalid size {obj.size}."
                            )

                        obj.data = BNKObjectData()
                        obj_offset = bs.tell()
                        obj_end = obj_offset + obj.size - 4
                        if obj_end > section_end:
                            raise ValueError(
                                f"BNK: HIRC object {obj.id} extends beyond the HIRC section."
                            )

                        if obj.type == BNKObjectType.Sound:
                            sound = obj.data
                            bs.pad(4)  # source plugin ID
                            if version <= 89:
                                sound.stream_type, = bs.read_u32()
                            else:
                                sound.stream_type, = bs.read_u8()
                            sound.wem_id, sound.source_id = bs.read_u32(2)
                            bs.pad(7 if version <= 89 else 8)
                            sound.object_id, = bs.read_u32()

                        elif obj.type == BNKObjectType.Action:
                            action = obj.data
                            action.scope, = bs.read_u8()
                            action.type, = bs.read_u8()
                            if action.type == 25:
                                bs.pad(5)
                                BNKHelper.skip_init_params(bs, version)
                                action.switch_group_id, action.switch_id = bs.read_u32(2)
                            else:
                                action.object_id, = bs.read_u32()

                        elif obj.type == BNKObjectType.Event:
                            event = obj.data
                            if version <= 122:
                                action_id_count, = bs.read_u32()
                            else:
                                action_id_count = BNKHelper.read_varint(bs)
                            event.action_ids = BNKHelper.read_u32_array(
                                bs,
                                action_id_count,
                                obj_end,
                                obj.id,
                                'event action',
                            )

                        elif obj.type == BNKObjectType.RandomOrSequenceContainer:
                            container = obj.data
                            container.switch_container_id, _ = BNKHelper.skip_base_params(
                                bs, version, has_feedback
                            )
                            BNKHelper.skip_ranseq_initial_values(bs, version)
                            child_count, = bs.read_u32()
                            container.sound_ids = BNKHelper.read_u32_array(
                                bs,
                                child_count,
                                obj_end,
                                obj.id,
                                'random/sequence child',
                            )

                        elif obj.type == BNKObjectType.SwitchContainer:
                            container = obj.data
                            container.parent_id = BNKHelper.skip_base_params(
                                bs, version, has_feedback
                            )
                            container.group_type, = bs.read_u8()
                            if version <= 0x59:
                                bs.pad(3)
                            container.group_id, = bs.read_u32()
                            bs.pad(5)  # default switch ID + continuous-validation flag
                            child_count, = bs.read_u32()
                            container.child_ids = BNKHelper.read_u32_array(
                                bs,
                                child_count,
                                obj_end,
                                obj.id,
                                'switch child',
                            )

                        elif obj.type in (
                            BNKObjectType.MusicSegment,
                            BNKObjectType.MusicPlaylistContainer,
                        ):
                            segment = obj.data
                            bs.pad(1)
                            segment.sound_id, segment.music_switch_id = BNKHelper.skip_base_params(
                                bs, version, has_feedback
                            )
                            track_count, = bs.read_u32()
                            segment.music_track_ids = BNKHelper.read_u32_array(
                                bs,
                                track_count,
                                obj_end,
                                obj.id,
                                'music track',
                            )

                        elif obj.type == BNKObjectType.MusicTrack:
                            track = obj.data
                            bs.pad(1)
                            bs.pad(14 * bs.read_u32()[0])
                            playlist_count, = bs.read_u32()
                            bs.pad(playlist_count * 44)
                            track.track_count, = bs.read_u32()
                            bs.pad(0 - 4 - playlist_count * 44)

                            track.wem_ids = [0] * track.track_count
                            for _ in range(playlist_count):
                                track_index, wem_id, event_id = bs.read_u32(3)
                                play_at, begin_strim_offset, end_trim_offset, source_duration = bs.read_f64(4)
                                if track_index < track.track_count:
                                    track.wem_ids[track_index] = wem_id
                            bs.pad(4)
                            BNKHelper.skip_clip_automation(bs)
                            track.parent_id, _ = BNKHelper.skip_base_params(
                                bs, version, has_feedback
                            )
                            if bs.read_u8()[0] == 3:
                                track.has_switch_ids = True
                                bs.pad(1)
                                track.switch_group_id, = bs.read_u32()
                                bs.pad(8)
                                track.switch_ids = bs.read_u32(track.track_count)

                        elif obj.type == BNKObjectType.MusicSwitchContainer:
                            container = obj.data
                            bs.pad(1)
                            container.parent_id, _ = BNKHelper.skip_base_params(
                                bs, version, has_feedback
                            )
                            child_count, = bs.read_u32()
                            container.child_ids = BNKHelper.read_u32_array(
                                bs,
                                child_count,
                                obj_end,
                                obj.id,
                                'music-switch child',
                            )
                            bs.pad(23)
                            bs.pad(24 * bs.read_u32()[0])
                            rule_count, = bs.read_u32()
                            for _ in range(rule_count):
                                bs.pad(4 * bs.read_u32()[0])
                                bs.pad(4 * bs.read_u32()[0])
                                bs.pad(45 if version <= 0x84 else 47)
                                trans_obj, = bs.read_u8()
                                if trans_obj > 0:
                                    bs.pad(30)
                            bs.pad(1)
                            argument_count, = bs.read_u32()
                            container.argument_group_ids = bs.read_u32(argument_count)
                            container.argument_group_type = bs.read_u8(argument_count)
                            tree_size, = bs.read_u32()
                            bs.pad(1)
                            container.node_count = tree_size // 12
                            container.nodes = []
                            for _ in range(container.node_count):
                                container.nodes.append(bs.read_u32(2))
                                bs.pad(4)

                        parsed_size = bs.tell() - obj_offset + 4
                        if parsed_size > obj.size:
                            raise ValueError(
                                f"BNK: HIRC parser over-read object {obj.id} "
                                f"({obj.type}); parsed {parsed_size} bytes, "
                                f"declared {obj.size}."
                            )
                        if parsed_size < obj.size:
                            bs.pad(obj.size - parsed_size)
                        hirc.objects.append(obj)

                else:
                    section.data = bs.read(section.size)
                    self.unknown_sections.append(section)

                if bs.tell() > section_end:
                    raise ValueError(
                        f"BNK: Parser over-read section {section.signature!r}."
                    )
                if bs.tell() < section_end:
                    bs.seek(section_end)

            return self

    def write(self, path, wem_datas, raw=False):
        with BytesStream.writer(path, raw) as bs:

            # -------------------------
            # BKHD
            # -------------------------
            bs.write_s('BKHD')

            # Preserve original BKHD data when available
            if self.bkhd is not None:
                bkhd_unk = getattr(self.bkhd, 'unk', b'')
                bkhd_size = 8 + len(bkhd_unk)

                bs.write_u32(
                    bkhd_size,
                    self.bkhd.version,
                    self.bkhd.id
                )
                bs.write(bkhd_unk)
            else:
                # Fallback for newly created banks
                bs.write_u32(32, 134, 0)
                bs.write(
                    b'>]p\x17\x00\x00\x00\x00\xfa\x00\x00\x00'
                    b'\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
                )

            # -------------------------
            # DIDX
            # -------------------------
            wem_data_offsets = []

            bs.write_s('DIDX')
            bs.write_u32(len(self.didx.wems) * 12)

            for i, wem in enumerate(self.didx.wems):
                wem_data_offsets.append(bs.tell() + 4)

                wem.size = len(wem_datas[i])

                # ID, Offset placeholder, Size
                bs.write_u32(wem.id, 0, wem.size)

            # -------------------------
            # Calculate DATA size
            # Riot aligns WEMs to 16 bytes
            # -------------------------
            data_size = 0

            for wem_data in wem_datas:
                data_size += len(wem_data)

                # Align next WEM to 16 bytes
                data_size = (data_size + 15) & ~15

            # Do not add unnecessary padding after the final WEM
            if wem_datas:
                data_size = (
                    data_size
                    - ((16 - (len(wem_datas[-1]) % 16)) % 16)
                )

            # -------------------------
            # DATA
            # -------------------------
            bs.write_s('DATA')
            bs.write_u32(data_size)

            start_offset = bs.tell()

            for i, wem_data in enumerate(wem_datas):

                # Current position relative to DATA start
                data_offset = bs.tell()

                # Write correct DIDX offset
                bs.seek(wem_data_offsets[i])
                bs.write_u32(data_offset - start_offset)

                # Return to DATA
                bs.seek(data_offset)

                # Write WEM
                bs.write(wem_data)

                # Pad between WEMs to 16-byte alignment
                if i < len(wem_datas) - 1:
                    padding = (-len(wem_data)) % 16

                    if padding:
                        bs.write(b'\x00' * padding)

            return bs.raw() if raw else None
