#!/usr/bin/env python3
"""Inspect or move complete MHGU armor ARC slots."""

import argparse
import struct
import zlib
from pathlib import Path

ARC_HEADER = b"ARC\0"
RMODEL = 0x58A15856
MRL_RESOURCE = 0x2749C8A8
XFS_RESOURCE = 0x66C89ED2
HIDDEN_HAIR_FLAGS = (0xFC00, 0x81FF)
HAIRSTYLE_COUNT = 32
HAIRSTYLE_ENTRY_SIZE = 20
HAIRSTYLE_ENTRY_PREFIX = b"\x05\x00"
HAIRSTYLE_ENTRY_SUFFIX = b"\x10\x00\x00\x00\x01\x00\x00\x00"
MOD_HEADER_SIZE = 64
BONE_INFO_SIZE = 24
BONE_MATRIX_SIZE = 64
BONE_LUT_SIZE = 256
BONE_MAP_RECORD_SIZE = 32


def parse_arc(data):
    if len(data) < 12 or data[:4] != ARC_HEADER:
        raise ValueError("invalid ARC header")
    version, count = struct.unpack_from("<HH", data, 4)
    if version != 17 or 12 + count * 80 > len(data):
        raise ValueError("unsupported ARC version or incomplete entry table")

    entries = []
    for index in range(count):
        table = 12 + index * 80
        raw_name = data[table:table + 64]
        name = raw_name.split(b"\0", 1)[0].decode("ascii", "replace")
        resource_type, size, flags, offset = struct.unpack_from("<IIII", data, table + 64)
        entries.append({
            "index": index,
            "name": name,
            "raw_name": raw_name,
            "resource_type": resource_type,
            "size": size,
            "flags": flags,
            "offset": offset,
        })
    return entries


def model_info(data, entry):
    blob = data[entry["offset"]:entry["offset"] + entry["size"]]
    if entry["flags"] & 0x40000000:
        blob = zlib.decompress(blob)
    if len(blob) < 28 or blob[:4] != b"MOD\0":
        return None
    bones = struct.unpack_from("<H", blob, 6)[0]
    vertices, indices = struct.unpack_from("<II", blob, 12)
    vertex_bytes = struct.unpack_from("<I", blob, 24)[0]
    return bones, vertices, indices, vertex_bytes


def _mod_rig_layout(mod):
    if len(mod) < MOD_HEADER_SIZE or mod[:4] != b"MOD\0":
        raise ValueError("invalid MOD model header")

    bone_count = struct.unpack_from("<H", mod, 6)[0]
    bone_map_count = struct.unpack_from("<I", mod, 32)[0]
    ptr_bone, ptr_bone_map, ptr_mat_id = struct.unpack_from("<III", mod, 36)
    if bone_count == 0:
        raise ValueError("model has no bones")

    lut_start = ptr_bone + bone_count * (
        BONE_INFO_SIZE + 2 * BONE_MATRIX_SIZE
    )
    lut_end = lut_start + BONE_LUT_SIZE
    if (
        ptr_bone < MOD_HEADER_SIZE
        or lut_end > len(mod)
        or ptr_bone_map < lut_end
        or ptr_mat_id < ptr_bone_map + bone_map_count * BONE_MAP_RECORD_SIZE
        or ptr_mat_id > len(mod)
    ):
        raise ValueError("invalid MOD bone-section pointers")

    bone_ids = tuple(
        mod[ptr_bone + index * BONE_INFO_SIZE]
        for index in range(bone_count)
    )
    return {
        "bone_count": bone_count,
        "bone_map_count": bone_map_count,
        "ptr_bone": ptr_bone,
        "ptr_bone_map": ptr_bone_map,
        "ptr_mat_id": ptr_mat_id,
        "lut_start": lut_start,
        "bone_ids": bone_ids,
        "lut": mod[lut_start:lut_end],
    }


def _normalize_mod_rig(mod, reference_mod):
    source = _mod_rig_layout(mod)
    reference = _mod_rig_layout(reference_mod)
    if source["bone_count"] != reference["bone_count"]:
        raise ValueError(
            f"model has {source['bone_count']} bones; reference rig has "
            f"{reference['bone_count']}"
        )
    if source["bone_ids"] != reference["bone_ids"]:
        raise ValueError("model bone order does not match the reference rig")
    if source["lut"] != reference["lut"]:
        raise ValueError("model bone lookup table does not match the reference rig")
    if source["bone_map_count"] != reference["bone_map_count"]:
        raise ValueError(
            f"model has {source['bone_map_count']} bone-map records; reference "
            f"rig has {reference['bone_map_count']}"
        )
    source_section_size = source["ptr_bone_map"] - source["ptr_bone"]
    reference_section_size = (
        reference["ptr_bone_map"] - reference["ptr_bone"]
    )
    if source_section_size != reference_section_size:
        raise ValueError("model bone-section layout does not match the reference rig")

    result = bytearray(mod)
    result[
        source["ptr_bone"]:source["ptr_bone_map"]
    ] = reference_mod[
        reference["ptr_bone"]:reference["ptr_bone_map"]
    ]
    map_size = source["bone_map_count"] * BONE_MAP_RECORD_SIZE
    result[
        source["ptr_bone_map"]:source["ptr_bone_map"] + map_size
    ] = reference_mod[
        reference["ptr_bone_map"]:reference["ptr_bone_map"] + map_size
    ]
    return bytes(result)


def normalize_arc_rig(data, reference_mod):
    entries = parse_arc(data)
    first_resource = min(
        (entry["offset"] for entry in entries),
        default=12 + len(entries) * 80,
    )
    resources = []
    normalized_models = 0

    for entry in entries:
        start = entry["offset"]
        end = start + entry["size"]
        if start < 0 or end > len(data):
            raise ValueError(f"incomplete ARC resource: {entry['name']}")
        payload = bytes(data[start:end])
        if entry["resource_type"] == RMODEL:
            compressed = bool(entry["flags"] & 0x40000000)
            try:
                mod = zlib.decompress(payload) if compressed else payload
            except zlib.error as exc:
                raise ValueError(
                    f"could not decompress model resource {entry['name']}"
                ) from exc
            if mod[:4] == b"MOD\0":
                if len(mod) < 16 or struct.unpack_from("<I", mod, 12)[0] == 0:
                    resources.append((
                        bytes(entry["raw_name"]),
                        entry["resource_type"],
                        entry["flags"],
                        payload,
                    ))
                    continue
                try:
                    mod = _normalize_mod_rig(mod, reference_mod)
                except ValueError as exc:
                    raise ValueError(
                        f"cannot normalize {entry['name']}: {exc}"
                    ) from exc
                payload = zlib.compress(mod) if compressed else mod
                normalized_models += 1
            elif len(payload) > 0:
                raise ValueError(
                    f"cannot normalize {entry['name']}: invalid MOD model header"
                )
        resources.append((
            bytes(entry["raw_name"]),
            entry["resource_type"],
            entry["flags"],
            payload,
        ))

    if normalized_models == 0:
        raise ValueError("ARC contains no rModel with vertices to normalize")
    return _build_arc(data, resources, first_resource)


def _hide_hunter_hair(xfs):
    if (
        len(xfs) < 8
        or xfs[:4] != b"XFS\0"
        or struct.unpack_from("<H", xfs, 4)[0] != 16
        or b"mDispFlag0\0" not in xfs
        or b"mDispFlag1\0" not in xfs
    ):
        raise ValueError("unsupported XFS hairstyle display-flag resource")

    first_entry = HAIRSTYLE_ENTRY_PREFIX + b"\x02\x00" + HAIRSTYLE_ENTRY_SUFFIX
    start = xfs.find(first_entry)
    if start < 0 or xfs.find(first_entry, start + 1) >= 0:
        raise ValueError("could not locate the XFS hairstyle display-flag table")

    result = bytearray(xfs)
    for hairstyle in range(HAIRSTYLE_COUNT):
        entry = start + hairstyle * HAIRSTYLE_ENTRY_SIZE
        entry_prefix = (
            HAIRSTYLE_ENTRY_PREFIX
            + struct.pack("<H", hairstyle + 2)
            + HAIRSTYLE_ENTRY_SUFFIX
        )
        if result[entry:entry + len(entry_prefix)] != entry_prefix:
            raise ValueError("incomplete or unsupported XFS hairstyle flag table")
        struct.pack_into("<H", result, entry + 12, HIDDEN_HAIR_FLAGS[0])
        struct.pack_into("<H", result, entry + 18, HIDDEN_HAIR_FLAGS[1])
    return bytes(result)


def _build_arc(data, resources, first_resource):
    table_end = 12 + len(resources) * 80
    data_start = max(first_resource, table_end)
    output = bytearray(data[:12])
    struct.pack_into("<H", output, 6, len(resources))
    output.extend(b"\0" * (len(resources) * 80))
    output.extend(b"\0" * (data_start - len(output)))
    for index, (name, resource_type, flags, payload) in enumerate(resources):
        table = 12 + index * 80
        offset = len(output)
        output[table:table + 64] = name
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


def ensure_helm_xfs(data, *reference_helms):
    entries = parse_arc(data)
    if any(entry["resource_type"] == XFS_RESOURCE for entry in entries):
        return bytes(data)

    reference_xfs = None
    for reference_helm in reference_helms:
        reference_entries = parse_arc(reference_helm)
        xfs_entries = [
            entry for entry in reference_entries
            if entry["resource_type"] == XFS_RESOURCE
        ]
        if not xfs_entries:
            continue
        if len(xfs_entries) != 1:
            raise ValueError("reference helm ARC must contain exactly one XFS resource")
        reference_xfs = (reference_helm, xfs_entries[0])
        break
    if reference_xfs is None:
        raise ValueError("neither input helm ARC contains an XFS resource")

    reference_helm, entry = reference_xfs
    payload = reference_helm[entry["offset"]:entry["offset"] + entry["size"]]
    if len(payload) != entry["size"]:
        raise ValueError("incomplete XFS resource in reference helm ARC")

    model_entry = next(
        (
            current for current in entries
            if current["resource_type"] == RMODEL
        ),
        None,
    )
    xfs_name = (
        bytes(model_entry["raw_name"])
        if model_entry
        else bytes(entry["raw_name"])
    )
    resources = []
    for current in entries:
        start = current["offset"]
        end = start + current["size"]
        if end > len(data):
            raise ValueError(f"incomplete ARC resource: {current['name']}")
        resources.append((
            bytes(current["raw_name"]),
            current["resource_type"],
            current["flags"],
            bytes(data[start:end]),
        ))
    resources.append((
        xfs_name,
        entry["resource_type"],
        entry["flags"],
        bytes(payload),
    ))
    first_resource = min(
        (current["offset"] for current in entries),
        default=12 + len(entries) * 80,
    )
    return _build_arc(data, resources, first_resource)


def _replace_padded_path(data, source, target):
    if len(source) == len(target):
        return data.replace(source, target)

    result = bytearray(data)
    position = 0
    while True:
        position = data.find(source, position)
        if position < 0:
            break
        string_end = data.find(b"\0", position + len(source))
        if string_end < 0:
            raise ValueError(
                "cannot resize an internal path without a null-terminated padded field"
            )

        suffix = data[position + len(source):string_end]
        if suffix and (
            suffix[0] not in (ord("_"), ord("+"))
            or any(
                not (
                    48 <= character <= 57
                    or 65 <= character <= 90
                    or 97 <= character <= 122
                    or character in b"_+-."
                )
                for character in suffix
            )
        ):
            raise ValueError("unsupported data follows the internal path in its field")

        field_end = string_end + 1
        while field_end < len(data) and data[field_end] == 0:
            field_end += 1
        field_size = field_end - position
        replacement = target + suffix + b"\0"
        if len(replacement) > field_size:
            raise ValueError(
                "target internal path does not fit the padded source path field"
            )

        result[position:field_end] = (
            replacement + b"\0" * (field_size - len(replacement))
        )
        position = field_end
    return bytes(result)


def rewrite_arc(
    data,
    source_path=None,
    target_path=None,
    hide_hunter_head_hair=False,
):
    if bool(source_path) != bool(target_path):
        raise ValueError("provide both source_path and target_path")
    if source_path and source_path != target_path:
        source = source_path.encode("ascii")
        target = target_path.encode("ascii")
    else:
        source = target = None

    if source is None and not hide_hunter_head_hair:
        return bytes(data)

    entries = parse_arc(data)
    first_resource = min(
        (entry["offset"] for entry in entries),
        default=12 + len(entries) * 80,
    )
    rewritten = []

    for entry in entries:
        offset = entry["offset"]
        end = offset + entry["size"]
        if offset < 0 or end > len(data):
            raise ValueError(f"incomplete ARC resource: {entry['name']}")
        payload = bytes(data[offset:end])
        name = bytes(entry["raw_name"])
        if source and source in name:
            name = _replace_padded_path(name, source, target)

        rewrite_xfs = (
            entry["resource_type"] == XFS_RESOURCE
            and hide_hunter_head_hair
        )
        if entry["resource_type"] == MRL_RESOURCE or rewrite_xfs:
            material = payload
            compressed = bool(entry["flags"] & 0x40000000)
            if compressed:
                try:
                    material = zlib.decompress(payload)
                except zlib.error as exc:
                    raise ValueError(
                        f"could not decompress resource {entry['name']}"
                    ) from exc

            if (
                entry["resource_type"] == MRL_RESOURCE
                and source
                and source in material
            ):
                material = _replace_padded_path(material, source, target)
                payload = zlib.compress(material) if compressed else material
            elif rewrite_xfs:
                material = _hide_hunter_hair(material)
                payload = zlib.compress(material) if compressed else material

        rewritten.append((name, entry["resource_type"], entry["flags"], payload))

    return _build_arc(data, rewritten, first_resource)


def list_arc(path):
    data = path.read_bytes()
    print(f"{path}")
    for entry in parse_arc(data):
        kind = "rModel" if entry["resource_type"] == RMODEL else f"0x{entry['resource_type']:08X}"
        extra = ""
        if entry["resource_type"] == RMODEL:
            info = model_info(data, entry)
            if info:
                bones, vertices, indices, vertex_bytes = info
                extra = (
                    f" bones={bones} vertices={vertices} "
                    f"indices={indices} vertex_bytes={vertex_bytes}"
                )
        print(f"[{entry['index']:02d}] {kind} {entry['name']}{extra}")


def copy_slot(source, out, rewrite_from=None, rewrite_to=None):
    data = source.read_bytes()
    entries = parse_arc(data)
    models = [entry for entry in entries if entry["resource_type"] == RMODEL]
    if not models:
        raise ValueError(f"{source}: no rModel resource found")

    if rewrite_from or rewrite_to:
        if not rewrite_from or not rewrite_to:
            raise ValueError("provide both --rewrite-from and --rewrite-to")
        data = rewrite_arc(data, rewrite_from, rewrite_to)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f"copied slot resource: {source} -> {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    inspect = sub.add_parser("list", help="list ARC resources")
    inspect.add_argument("arc", type=Path)

    copy = sub.add_parser("copy-slot", help="copy a complete ARC to another slot")
    copy.add_argument("source", type=Path)
    copy.add_argument("output", type=Path)
    copy.add_argument("--rewrite-from")
    copy.add_argument("--rewrite-to")

    args = parser.parse_args()
    if args.command == "list":
        list_arc(args.arc)
    else:
        copy_slot(
            args.source,
            args.output,
            args.rewrite_from,
            args.rewrite_to,
        )


if __name__ == "__main__":
    main()
