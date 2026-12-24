from . import hash_helper


def _matches_name(value, name):
    """Match either a resolved BIN name or its original FNV hash."""
    return (
        value == name
        or value == hash_helper.Storage.bin_hashes[name]
    )


def find_mMaskDataMap(bin):
    found_animation_graph = False
    for entry in bin.entries:
        if not _matches_name(entry.type, 'animationGraphData'):
            continue

        found_animation_graph = True
        for field in entry.data:
            if _matches_name(field.hash, 'mMaskDataMap'):
                return field

    if found_animation_graph:
        raise Exception('mask_viewer: Error: No mMaskDataMap in this BIN.')
    raise Exception('mask_viewer: Error: Not Animation BIN.')


def get_weights(bin):
    mask_data = {}
    mMaskDataMap = find_mMaskDataMap(bin)
    for mask_name, MaskData in mMaskDataMap.data.items():
        for field in MaskData.data:
            if _matches_name(field.hash, 'mWeightList'):
                mask_data[mask_name] = field.data
                break
    return mask_data


def set_weights(bin, mask_data):
    mMaskDataMap = find_mMaskDataMap(bin)
    for mask_name, MaskData in mMaskDataMap.data.items():
        for field in MaskData.data:
            if _matches_name(field.hash, 'mWeightList'):
                field.data = mask_data[mask_name]
                break
