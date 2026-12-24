from . import hash_helper


def _matches_name(value, name):
    """Match either a resolved BIN name or its original FNV hash."""
    return (
        value == name
        or value == hash_helper.Storage.bin_hashes[name]
    )


def find_mMaskDataMap(bin):
    found_animation_graph = False
    animation_graph_hash = hash_helper.Storage.bin_hashes['animationGraphData']
    mask_map_hash = hash_helper.Storage.bin_hashes['mMaskDataMap']

    for entry in bin.entries:
        if entry.type not in ('animationGraphData', animation_graph_hash):
            continue

        found_animation_graph = True
        for field in entry.data:
            if field.hash in ('mMaskDataMap', mask_map_hash):
                return field

    if found_animation_graph:
        raise Exception('mask_viewer: Error: No mMaskDataMap in this BIN.')
    raise Exception('mask_viewer: Error: Not Animation BIN.')


def get_weights(bin):
    mask_data = {}
    mMaskDataMap = find_mMaskDataMap(bin)
    weight_list_hash = hash_helper.Storage.bin_hashes['mWeightList']

    for mask_name, MaskData in mMaskDataMap.data.items():
        for field in MaskData.data:
            if field.hash in ('mWeightList', weight_list_hash):
                mask_data[mask_name] = field.data
                break
    return mask_data


def set_weights(bin, mask_data):
    mMaskDataMap = find_mMaskDataMap(bin)
    weight_list_hash = hash_helper.Storage.bin_hashes['mWeightList']

    for mask_name, MaskData in mMaskDataMap.data.items():
        for field in MaskData.data:
            if field.hash in ('mWeightList', weight_list_hash):
                field.data = mask_data[mask_name]
                break
