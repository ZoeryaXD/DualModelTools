import struct
import unittest
import zlib

from arc_slot_tool import (
    ARC_HEADER,
    HAIRSTYLE_COUNT,
    HAIRSTYLE_ENTRY_PREFIX,
    HAIRSTYLE_ENTRY_SIZE,
    HAIRSTYLE_ENTRY_SUFFIX,
    HIDDEN_HAIR_FLAGS,
    MRL_RESOURCE,
    RMODEL,
    XFS_RESOURCE,
    ensure_helm_xfs,
    normalize_arc_rig,
    parse_arc,
    rewrite_arc,
)


def make_xfs(flags=(0, 0)):
    xfs = bytearray(b"XFS\0" + struct.pack("<H", 16) + b"\0\0")
    xfs.extend(b"mDispFlag0\0mDispFlag1\0")
    for hairstyle in range(HAIRSTYLE_COUNT):
        xfs.extend(
            HAIRSTYLE_ENTRY_PREFIX
            + struct.pack("<H", hairstyle + 2)
            + HAIRSTYLE_ENTRY_SUFFIX
            + struct.pack("<H", flags[0])
            + b"\x01\x00\x00\x00"
            + struct.pack("<H", flags[1])
        )
    return bytes(xfs)


def make_arc(resources):
    output = bytearray(12 + len(resources) * 80)
    output[:4] = ARC_HEADER
    struct.pack_into("<HH", output, 4, 17, len(resources))
    for index, (resource_type, flags, payload) in enumerate(resources):
        table = 12 + index * 80
        name = f"player\\mod\\m\\pl001\\entry{index}".encode("ascii")
        output[table:table + 64] = name.ljust(64, b"\0")
        offset = len(output)
        struct.pack_into(
            "<IIII",
            output,
            table + 64,
            resource_type,
            len(payload),
            flags,
            offset,
        )
        output.extend(payload)
    return bytes(output)


def xfs_resource(arc):
    entry = next(
        entry for entry in parse_arc(arc)
        if entry["resource_type"] == XFS_RESOURCE
    )
    payload = arc[entry["offset"]:entry["offset"] + entry["size"]]
    return zlib.decompress(payload) if entry["flags"] & 0x40000000 else payload


def make_mod(
    bone_ids,
    lut,
    bone_map_count=2,
    vertices=1,
    section_fill=0x11,
    map_fill=0x22,
):
    bone_count = len(bone_ids)
    ptr_bone = 64
    ptr_bone_map = (
        ptr_bone + bone_count * (24 + 2 * 64) + 256
    )
    ptr_mat_id = ptr_bone_map + bone_map_count * 32
    mod = bytearray(ptr_mat_id + 8)
    mod[:4] = b"MOD\0"
    struct.pack_into("<H", mod, 6, bone_count)
    struct.pack_into("<II", mod, 12, vertices, vertices * 3)
    struct.pack_into("<I", mod, 24, 28 * vertices)
    struct.pack_into("<I", mod, 32, bone_map_count)
    struct.pack_into("<III", mod, 36, ptr_bone, ptr_bone_map, ptr_mat_id)
    mod[ptr_bone:ptr_bone_map] = bytes([section_fill]) * (
        ptr_bone_map - ptr_bone
    )
    for index, bone_id in enumerate(bone_ids):
        mod[ptr_bone + index * 24] = bone_id
    lut_start = ptr_bone + bone_count * (24 + 2 * 64)
    mod[lut_start:lut_start + 256] = lut
    mod[ptr_bone_map:ptr_mat_id] = bytes([map_fill]) * (
        ptr_mat_id - ptr_bone_map
    )
    mod[ptr_mat_id:] = b"meshtail"
    return bytes(mod)


class ArcHairFlagTests(unittest.TestCase):
    def test_path_rewrite_preserves_compressed_and_uncompressed_mrls(self):
        source_path = b"player\\mod\\m\\pl001\\m_helm001"
        target_path = b"player\\mod\\m\\pl001\\m_body001"
        self.assertEqual(len(source_path), len(target_path))
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                payload = zlib.compress(source_path) if compressed else source_path
                flags = 0x40000000 if compressed else 0
                source = bytearray(make_arc([(MRL_RESOURCE, flags, payload)]))
                source[12:76] = source_path.ljust(64, b"\0")

                result = rewrite_arc(source, source_path.decode(), target_path.decode())
                entry = parse_arc(result)[0]
                rewritten = result[entry["offset"]:entry["offset"] + entry["size"]]
                if compressed:
                    rewritten = zlib.decompress(rewritten)

                self.assertEqual(entry["name"], target_path.decode())
                self.assertEqual(rewritten, target_path)

    def test_path_rewrite_supports_longer_paths_in_padded_mrl_fields(self):
        source_path = b"player\\mod\\m\\pl001\\m_arm001"
        target_path = b"player\\mod\\m\\pl001\\m_body001"
        padding = b"\0" * 24
        expected = target_path + b"_BM\0" + padding[:-1]

        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                payload = source_path + b"_BM\0" + padding
                flags = 0x40000000 if compressed else 0
                if compressed:
                    payload = zlib.compress(payload)
                source = bytearray(make_arc([
                    (MRL_RESOURCE, flags, payload),
                    (0x241F5DEB, 0, b"texture"),
                ]))
                source[12:76] = source_path.ljust(64, b"\0")
                texture_name = source_path + b"_BM+A"
                source[92:156] = texture_name.ljust(64, b"\0")

                result = rewrite_arc(source, source_path.decode(), target_path.decode())
                entries = parse_arc(result)
                entry = entries[0]
                rewritten = result[entry["offset"]:entry["offset"] + entry["size"]]
                if compressed:
                    rewritten = zlib.decompress(rewritten)

                self.assertEqual(entry["name"], target_path.decode())
                self.assertEqual(entries[1]["name"], (target_path + b"_BM+A").decode())
                self.assertEqual(rewritten, expected)

    def test_path_rewrite_supports_shorter_paths_in_padded_mrl_fields(self):
        source_path = b"player\\mod\\m\\pl001\\m_body001"
        target_path = b"player\\mod\\m\\pl001\\m_arm001"
        padding = b"\0" * 24
        expected = target_path + b"_BM\0" + padding + b"\0"
        payload = source_path + b"_BM\0" + padding
        source = bytearray(make_arc([(MRL_RESOURCE, 0, payload)]))
        source[12:76] = source_path.ljust(64, b"\0")

        result = rewrite_arc(source, source_path.decode(), target_path.decode())
        entry = parse_arc(result)[0]

        self.assertEqual(entry["name"], target_path.decode())
        self.assertEqual(
            result[entry["offset"]:entry["offset"] + entry["size"]],
            expected,
        )

    def test_path_rewrite_rejects_longer_path_without_mrl_padding(self):
        source_path = b"player\\mod\\m\\pl001\\m_arm001"
        target_path = b"player\\mod\\m\\pl001\\m_body001"
        payload = source_path + b"_BM\0"
        source = bytearray(make_arc([(MRL_RESOURCE, 0, payload)]))
        source[12:76] = source_path.ljust(64, b"\0")

        with self.assertRaisesRegex(ValueError, "does not fit the padded"):
            rewrite_arc(source, source_path.decode(), target_path.decode())

    def test_rewrite_sets_both_flags_for_every_hairstyle(self):
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                payload = make_xfs((0, 0))
                flags = 0x40000000 if compressed else 0
                if compressed:
                    payload = zlib.compress(payload)
                source = make_arc([(XFS_RESOURCE, flags, payload)])

                result = rewrite_arc(source, hide_hunter_head_hair=True)
                xfs = xfs_resource(result)
                first_entry = (
                    HAIRSTYLE_ENTRY_PREFIX
                    + b"\x02\x00"
                    + HAIRSTYLE_ENTRY_SUFFIX
                )
                start = xfs.index(first_entry)
                for hairstyle in range(HAIRSTYLE_COUNT):
                    entry = start + hairstyle * HAIRSTYLE_ENTRY_SIZE
                    self.assertEqual(
                        struct.unpack_from("<H", xfs, entry + 12)[0],
                        HIDDEN_HAIR_FLAGS[0],
                    )
                    self.assertEqual(
                        struct.unpack_from("<H", xfs, entry + 18)[0],
                        HIDDEN_HAIR_FLAGS[1],
                    )

    def test_missing_helm_xfs_is_copied_and_normalized(self):
        replacement = make_arc([(RMODEL, 0, b"model")])
        target_helm_without_xfs = make_arc([(RMODEL, 0, b"target model")])
        reference = make_arc([(XFS_RESOURCE, 0x40000000, zlib.compress(make_xfs()))])

        with_xfs = ensure_helm_xfs(
            replacement,
            target_helm_without_xfs,
            reference,
        )
        result = rewrite_arc(with_xfs, hide_hunter_head_hair=True)

        self.assertEqual(
            {entry["resource_type"] for entry in parse_arc(result)},
            {RMODEL, XFS_RESOURCE},
        )
        self.assertEqual(len(parse_arc(result)), 2)
        xfs = xfs_resource(result)
        first_entry = (
            HAIRSTYLE_ENTRY_PREFIX
            + b"\x02\x00"
            + HAIRSTYLE_ENTRY_SUFFIX
        )
        start = xfs.index(first_entry)
        self.assertEqual(
            struct.unpack_from("<H", xfs, start + 12)[0],
            HIDDEN_HAIR_FLAGS[0],
        )
        self.assertEqual(
            struct.unpack_from("<H", xfs, start + 18)[0],
            HIDDEN_HAIR_FLAGS[1],
        )
        with self.assertRaisesRegex(ValueError, "neither input helm ARC"):
            ensure_helm_xfs(replacement, target_helm_without_xfs)


class ArcRigNormalizationTests(unittest.TestCase):
    def setUp(self):
        self.bone_ids = (0, 17, 18, 19, 14, 15, 16, 1, 2, 3, 4, 9, 10, 11, 12, 5, 6, 7, 8)
        self.lut = bytes(range(256))
        self.reference = make_mod(
            self.bone_ids,
            self.lut,
            section_fill=0xA1,
            map_fill=0xB2,
        )

    def test_normalizes_rig_and_bone_maps_for_compressed_and_plain_models(self):
        source_mod = make_mod(
            self.bone_ids,
            self.lut,
            section_fill=0x33,
            map_fill=0x44,
        )
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                flags = 0x40000000 if compressed else 0
                payload = zlib.compress(source_mod) if compressed else source_mod
                source_arc = make_arc([(RMODEL, flags, payload)])

                result = normalize_arc_rig(source_arc, self.reference)
                entry = parse_arc(result)[0]
                normalized = result[
                    entry["offset"]:entry["offset"] + entry["size"]
                ]
                if compressed:
                    normalized = zlib.decompress(normalized)

                source_layout = 64
                reference_map = struct.unpack_from("<I", self.reference, 40)[0]
                map_count = struct.unpack_from("<I", self.reference, 32)[0]
                map_end = reference_map + map_count * 32
                self.assertEqual(
                    normalized[source_layout:map_end],
                    self.reference[source_layout:map_end],
                )
                self.assertEqual(normalized[-8:], b"meshtail")
                self.assertEqual(entry["flags"], flags)

    def test_rejects_different_bone_order_and_lookup_table(self):
        reversed_ids = tuple(reversed(self.bone_ids))
        with self.assertRaisesRegex(ValueError, "bone order"):
            normalize_arc_rig(
                make_arc([(RMODEL, 0, make_mod(reversed_ids, self.lut))]),
                self.reference,
            )

        different_lut = bytes(reversed(range(256)))
        with self.assertRaisesRegex(ValueError, "lookup table"):
            normalize_arc_rig(
                make_arc([(RMODEL, 0, make_mod(self.bone_ids, different_lut))]),
                self.reference,
            )

    def test_rejects_different_bone_map_count(self):
        source_mod = make_mod(self.bone_ids, self.lut, bone_map_count=1)
        with self.assertRaisesRegex(ValueError, "bone-map records"):
            normalize_arc_rig(
                make_arc([(RMODEL, 0, source_mod)]),
                self.reference,
            )

    def test_rejects_arc_without_nonempty_model(self):
        empty_mod = make_mod(self.bone_ids, self.lut, vertices=0)
        with self.assertRaisesRegex(ValueError, "no rModel with vertices"):
            normalize_arc_rig(
                make_arc([(RMODEL, 0, empty_mod)]),
                self.reference,
            )


if __name__ == "__main__":
    unittest.main()
