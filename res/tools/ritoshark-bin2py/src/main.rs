use ritoshark::bin::{self, Bin, BinValue};
use ritoshark::hash::{xxh64, HashMapper};
use ritoshark::prelude::Parse;
use std::collections::HashSet;
use std::fs::{self, File};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::panic::{catch_unwind, AssertUnwindSafe};

// Keep the helper's per-file working set bounded for large folder conversions.
const MAX_BIN_SIZE: u64 = 128 * 1024 * 1024;
const BIN_TABLES: [&str; 4] = [
    "hashes.binentries.txt",
    "hashes.binhashes.txt",
    "hashes.bintypes.txt",
    "hashes.binfields.txt",
];

#[derive(Default)]
struct Options {
    manifest: Option<PathBuf>,
    cdtb_dir: Option<PathBuf>,
    extracted_dir: Option<PathBuf>,
    custom_dir: Option<PathBuf>,
}

fn parse_args() -> Result<Options, String> {
    let mut options = Options::default();
    let mut args = std::env::args_os().skip(1);
    while let Some(arg) = args.next() {
        let flag = arg.to_string_lossy();
        let value = args.next().ok_or_else(|| format!("missing value for {flag}"))?;
        let path = PathBuf::from(value);
        match flag.as_ref() {
            "--manifest" => options.manifest = Some(path),
            "--cdtb-dir" => options.cdtb_dir = Some(path),
            "--extracted-dir" => options.extracted_dir = Some(path),
            "--custom-dir" => options.custom_dir = Some(path),
            _ => return Err(format!("unknown argument: {flag}")),
        }
    }
    if options.manifest.is_none() {
        return Err("missing --manifest".to_string());
    }
    Ok(options)
}

fn hash_directories(options: &Options) -> Vec<PathBuf> {
    [
        options.cdtb_dir.as_ref(),
        options.extracted_dir.as_ref(),
        options.custom_dir.as_ref(),
    ]
    .into_iter()
    .flatten()
    .filter(|path| path.is_dir())
    .cloned()
    .collect()
}

// Load a table using the same effective precedence as LtMAO:
// CDTB < extracted < custom. BIN table category precedence is handled by
// loading entries, hashes, types, then fields, so fields win on collisions.
fn load_table(
    mapper: &mut HashMapper,
    path: &Path,
    key_width: usize,
    only_hashes: Option<&HashSet<u64>>,
) -> usize {
    let file = match File::open(path) {
        Ok(file) => file,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return 0,
        Err(error) => {
            eprintln!("Warning: could not open {}: {error}", path.display());
            return 0;
        }
    };

    let mut reader = BufReader::with_capacity(256 * 1024, file);
    let mut line = String::new();
    let mut loaded = 0;
    loop {
        line.clear();
        let read = match reader.read_line(&mut line) {
            Ok(0) => break,
            Ok(read) => read,
            Err(error) => {
                eprintln!("Warning: could not read {}: {error}", path.display());
                break;
            }
        };
        if read == 0 {
            break;
        }

        let trimmed = line.trim_end_matches(['\r', '\n']);
        let Some((hex, name)) = trimmed.split_once(' ') else {
            continue;
        };
        if hex.len() != key_width || name.is_empty() {
            continue;
        }
        let Ok(hash) = u64::from_str_radix(hex, 16) else {
            continue;
        };
        if let Some(wanted) = only_hashes {
            if !wanted.contains(&hash) {
                continue;
            }
        }
        mapper.insert(hash, name.to_string());
        loaded += 1;
    }
    loaded
}

fn load_bin_hashes(mapper: &mut HashMapper, directories: &[PathBuf]) -> usize {
    let mut loaded = 0;
    for table in BIN_TABLES {
        for directory in directories {
            loaded += load_table(mapper, &directory.join(table), 8, None);
        }
    }
    loaded
}

/// Find the mod root the same way Quartz does: the nearest ancestor containing
/// a `data` or `assets` directory. Its plain-path `files.txt` lives here.
fn mod_root(bin_path: &Path) -> Option<PathBuf> {
    let mut current = bin_path.parent();
    while let Some(directory) = current {
        if directory.join("data").is_dir() || directory.join("assets").is_dir() {
            return Some(directory.to_path_buf());
        }
        current = directory.parent();
    }
    None
}

/// Register only the `FILE` hashes this conversion actually needs from each
/// mod root's `files.txt`. The file is one relative asset path per line (no
/// hash column); XXH64 uses the same lowercase path convention as WAD paths.
///
/// Existing dictionary entries win, and the wanted set excludes numeric
/// Hash64 values so those can never be mistaken for file paths.
fn register_files_txt(
    mapper: &mut HashMapper,
    pairs: &[[String; 2]],
    wanted_file_hashes: &HashSet<u64>,
) -> usize {
    if wanted_file_hashes.is_empty() {
        return 0;
    }

    let roots: HashSet<PathBuf> = pairs
        .iter()
        .filter_map(|pair| mod_root(Path::new(&pair[0])))
        .collect();

    let mut registered = 0usize;
    for root in roots {
        let files_path = root.join("files.txt");
        let contents = match fs::read_to_string(&files_path) {
            Ok(contents) => contents,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
            Err(error) => {
                eprintln!("Warning: could not read {}: {error}", files_path.display());
                continue;
            }
        };

        for line in contents.lines() {
            // This is deliberately a plain path list. Never parse a hash prefix.
            let path = line.trim();
            if path.is_empty() {
                continue;
            }

            let hash = xxh64(path);
            if !wanted_file_hashes.contains(&hash) || mapper.get(hash).is_some() {
                continue;
            }

            mapper.insert(hash, path.to_string());
            registered += 1;
        }
    }
    registered
}

fn collect_bin_hashes(
    value: &BinValue,
    file_hashes: &mut HashSet<u64>,
    wide_hash_values: &mut HashSet<u64>,
) {
    match value {
        // Keep HASH[u64] values distinct from FILE hashes. Both are represented
        // as u64 internally, but only FILE is eligible for WAD-path resolution.
        BinValue::Hash64(hash) if *hash != 0 => {
            wide_hash_values.insert(*hash);
        }
        BinValue::File(hash) if *hash != 0 => {
            file_hashes.insert(*hash);
        }
        BinValue::List { items, .. } => {
            for item in items {
                collect_bin_hashes(item, file_hashes, wide_hash_values);
            }
        }
        BinValue::Map { entries, .. } => {
            for (key, value) in entries {
                collect_bin_hashes(key, file_hashes, wide_hash_values);
                collect_bin_hashes(value, file_hashes, wide_hash_values);
            }
        }
        BinValue::Pointer { fields, .. } | BinValue::Embed { fields, .. } => {
            for value in fields.values() {
                collect_bin_hashes(value, file_hashes, wide_hash_values);
            }
        }
        BinValue::Option { value: Some(value), .. } => {
            collect_bin_hashes(value, file_hashes, wide_hash_values);
        }
        _ => {}
    }
}

fn resolve_file_hashes(
    mapper: &mut HashMapper,
    directories: &[PathBuf],
    file_hashes: &HashSet<u64>,
) -> usize {
    if file_hashes.is_empty() {
        return 0;
    }

    let mut loaded = 0;
    // LCU is checked before game paths by LtMAO, so load game first and
    // LCU second. Source priority within each table is CDTB < extracted < custom.
    for table in ["hashes.game.txt", "hashes.lcu.txt"] {
        for directory in directories {
            loaded += load_table(
                mapper,
                &directory.join(table),
                16,
                Some(file_hashes),
            );
        }
    }
    loaded
}

fn read_bin(path: &Path) -> Result<Bin, String> {
    let metadata = fs::metadata(path)
        .map_err(|error| format!("could not inspect input: {error}"))?;
    if metadata.len() > MAX_BIN_SIZE {
        return Err(format!(
            "file exceeds the native reader limit of {} MiB",
            MAX_BIN_SIZE / (1024 * 1024)
        ));
    }
    let bytes = fs::read(path).map_err(|error| format!("could not read input: {error}"))?;
    match catch_unwind(AssertUnwindSafe(|| Bin::from_bytes(bytes.as_slice()))) {
        Ok(Ok(tree)) => Ok(tree),
        Ok(Err(error)) => Err(format!("RitoShark parser rejected this BIN: {error}")),
        Err(_) => Err("RitoShark parser panicked; using the compatibility reader".to_string()),
    }
}

/// Keep the empty linked-files section in canonical PROP text.
///
/// A number of legacy converters expect this section to exist even when the
/// BIN has no linked files. RitoShark's generic printer omits empty collections,
/// so restore this one required top-level section immediately after version.
fn ensure_linked_section(mut rendered: String) -> String {
    const LINKED_HEADER: &str = "linked: list[string] = {";
    let Some(version_start) = rendered.find("version: u32 = ") else {
        return rendered;
    };
    let Some(version_relative_end) = rendered[version_start..].find('\n') else {
        return rendered;
    };
    let insertion_point = version_start + version_relative_end + 1;

    if rendered[insertion_point..].starts_with(LINKED_HEADER) {
        return rendered;
    }

    rendered.insert_str(insertion_point, "linked: list[string] = {}\n");
    rendered
}

#[cfg(test)]
mod linked_section_tests {
    use super::ensure_linked_section;

    #[test]
    fn restores_empty_linked_section_after_version() {
        let input = concat!(
            "#PROP_text\n",
            "type: string = \"PROP\"\n",
            "version: u32 = 3\n",
            "entries: map[hash,embed] = {\n",
            "}\n",
        );
        let expected = concat!(
            "#PROP_text\n",
            "type: string = \"PROP\"\n",
            "version: u32 = 3\n",
            "linked: list[string] = {}\n",
            "entries: map[hash,embed] = {\n",
            "}\n",
        );

        assert_eq!(ensure_linked_section(input.to_string()), expected);
    }

    #[test]
    fn does_not_duplicate_a_populated_linked_section() {
        let input = concat!(
            "#PROP_text\n",
            "type: string = \"PROP\"\n",
            "version: u32 = 3\n",
            "linked: list[string] = {\n",
            "    \"DATA/Characters/Rengar/Animations/Skin0.bin\"\n",
            "}\n",
            "entries: map[hash,embed] = {\n",
            "}\n",
        );

        assert_eq!(ensure_linked_section(input.to_string()), input);
    }

    #[test]
    fn leaves_existing_empty_linked_section_unchanged() {
        let input = concat!(
            "#PTCH_text\n",
            "type: string = \"PTCH\"\n",
            "version: u32 = 3\n",
            "linked: list[string] = {}\n",
            "entries: map[hash,embed] = {\n",
            "}\n",
        );

        assert_eq!(ensure_linked_section(input.to_string()), input);
    }
}


fn line_without_ending(line: &str) -> &str {
    let line = line.strip_suffix('\n').unwrap_or(line);
    line.strip_suffix('\r').unwrap_or(line)
}

fn line_ending(line: &str) -> &str {
    if line.ends_with("\r\n") {
        "\r\n"
    } else if line.ends_with('\n') {
        "\n"
    } else if line.ends_with('\r') {
        "\r"
    } else {
        ""
    }
}

/// Find a token outside quoted strings and comments. This avoids treating an
/// equals sign or colon inside a quoted BIN path as structural syntax.
fn find_unquoted_sequence(line: &str, needle: &str) -> Option<usize> {
    let bytes = line.as_bytes();
    let needle = needle.as_bytes();
    let mut index = 0usize;
    let mut in_string = false;
    let mut escaped = false;

    while index < bytes.len() {
        let byte = bytes[index];
        if in_string {
            if escaped {
                escaped = false;
            } else if byte == b'\\' {
                escaped = true;
            } else if byte == b'"' {
                in_string = false;
            }
            index += 1;
            continue;
        }

        if byte == b'#' {
            break;
        }
        if byte == b'"' {
            in_string = true;
            index += 1;
            continue;
        }
        if bytes[index..].starts_with(needle) {
            return Some(index);
        }
        index += 1;
    }
    None
}

fn structural_brace_delta(line: &str) -> i32 {
    let mut depth = 0i32;
    let mut in_string = false;
    let mut escaped = false;

    for byte in line.bytes() {
        if in_string {
            if escaped {
                escaped = false;
            } else if byte == b'\\' {
                escaped = true;
            } else if byte == b'"' {
                in_string = false;
            }
            continue;
        }
        match byte {
            b'"' => in_string = true,
            b'#' => break,
            b'{' => depth += 1,
            b'}' => depth -= 1,
            _ => {}
        }
    }
    depth
}

fn is_hash64_literal(value: &str) -> bool {
    let value = value.trim_start();
    let end = value
        .find(|ch: char| ch.is_whitespace() || ch == ',' || ch == '}')
        .unwrap_or(value.len());
    let token = &value[..end];
    let Some(hex) = token.strip_prefix("0x") else {
        return false;
    };
    hex.len() == 16 && hex.bytes().all(|byte| byte.is_ascii_hexdigit())
}

fn is_class_token(value: &str) -> bool {
    let value = value.trim();
    if let Some(hex) = value.strip_prefix("0x") {
        return matches!(hex.len(), 8 | 16)
            && hex.bytes().all(|byte| byte.is_ascii_hexdigit());
    }

    let mut bytes = value.bytes();
    match bytes.next() {
        Some(byte) if byte == b'_' || byte.is_ascii_alphabetic() => {}
        _ => return false,
    }
    bytes.all(|byte| byte == b'_' || byte.is_ascii_alphanumeric())
}

/// Collapse only empty class/entry bodies (Class + an otherwise-empty block)
/// to Class {}. Empty lists/maps retain their own formatting because their
/// right-hand side has no class token (for example map[hash,embed] = { ... }).
fn compact_empty_structs(rendered: String) -> String {
    let lines: Vec<&str> = rendered.split_inclusive('\n').collect();
    if lines.len() < 2 {
        return rendered;
    }

    let mut output = String::with_capacity(rendered.len());
    let mut index = 0usize;
    while index < lines.len() {
        let line = lines[index];
        let raw = line_without_ending(line);
        let mut compacted = false;

        if index + 1 < lines.len() && raw.trim_end().ends_with('{') {
            if let Some(separator) = find_unquoted_sequence(raw, " = ") {
                let opening_brace = raw.rfind('{').unwrap_or(raw.len());
                let class_token = raw[separator + 3..opening_brace].trim();
                let closing = line_without_ending(lines[index + 1]);
                let indent = &raw[..raw.len() - raw.trim_start().len()];
                let closing_indent = &closing[..closing.len() - closing.trim_start().len()];

                if is_class_token(class_token)
                    && closing.trim() == "}"
                    && indent == closing_indent
                {
                    output.push_str(&raw[..opening_brace]);
                    output.push_str("{}");
                    output.push_str(line_ending(line));
                    index += 2;
                    compacted = true;
                }
            }
        }

        if !compacted {
            output.push_str(line);
            index += 1;
        }
    }
    output
}

/// Inspect the direct members of a list/option or map body. Nested struct
/// fields are ignored while inspecting a map's key/value columns.
fn container_hash_widths(
    lines: &[&str],
    declaration_line: usize,
    is_map: bool,
) -> (bool, bool) {
    let mut depth = structural_brace_delta(line_without_ending(lines[declaration_line]));
    if depth <= 0 {
        return (false, false);
    }

    let mut key_is_wide = false;
    let mut value_is_wide = false;

    for line in lines.iter().skip(declaration_line + 1) {
        let raw = line_without_ending(line);
        if depth == 1 {
            if is_map {
                if let Some(separator) = find_unquoted_sequence(raw, " = ") {
                    key_is_wide |= is_hash64_literal(&raw[..separator]);
                    value_is_wide |= is_hash64_literal(&raw[separator + 3..]);
                }
            } else {
                key_is_wide |= is_hash64_literal(raw);
            }
        }

        depth += structural_brace_delta(raw);
        if depth <= 0 {
            break;
        }
    }

    (key_is_wide, value_is_wide)
}

fn rewrite_hash_type(
    type_text: &str,
    line: &str,
    lines: &[&str],
    line_index: usize,
    assignment: usize,
) -> Option<String> {
    let trimmed = type_text.trim();
    if trimmed.eq_ignore_ascii_case("hash") {
        return is_hash64_literal(&line[assignment + 3..])
            .then(|| "hash[u64]".to_string());
    }

    let open = trimmed.find('[')?;
    if !trimmed.ends_with(']') {
        return None;
    }
    let base = trimmed[..open].trim().to_ascii_lowercase();
    let inner = &trimmed[open + 1..trimmed.len() - 1];

    match base.as_str() {
        "list" | "list2" | "option" if inner.trim().eq_ignore_ascii_case("hash") => {
            let (wide, _) = container_hash_widths(lines, line_index, false);
            wide.then(|| format!("{base}[hash[u64]]"))
        }
        "map" => {
            let (key_type, value_type) = inner.split_once(',')?;
            let key_is_hash = key_type.trim().eq_ignore_ascii_case("hash");
            let value_is_hash = value_type.trim().eq_ignore_ascii_case("hash");
            if !key_is_hash && !value_is_hash {
                return None;
            }
            let (key_wide, value_wide) = container_hash_widths(lines, line_index, true);
            let new_key = if key_is_hash && key_wide {
                "hash[u64]"
            } else {
                key_type.trim()
            };
            let new_value = if value_is_hash && value_wide {
                "hash[u64]"
            } else {
                value_type.trim()
            };
            if new_key == key_type.trim() && new_value == value_type.trim() {
                None
            } else {
                Some(format!("map[{new_key},{new_value}]"))
            }
        }
        _ => None,
    }
}

/// RitoShark prints Hash64 values as 16-digit literals but leaves their type as
/// hash. Explicitly annotate the width as hash[u64], including list/map/option
/// element types, so LeagueToolkit ritobin-tools cannot mistake them for FILE
/// values. FILE properties remain typed file and are never rewritten.
fn annotate_hash64_types(rendered: String) -> String {
    let lines: Vec<&str> = rendered.split_inclusive('\n').collect();
    let mut output = String::with_capacity(rendered.len() + 64);

    for (line_index, line) in lines.iter().enumerate() {
        let raw = line_without_ending(line);
        let Some(colon) = find_unquoted_sequence(raw, ":") else {
            output.push_str(line);
            continue;
        };
        let Some(relative_assignment) =
            find_unquoted_sequence(&raw[colon + 1..], " = ")
        else {
            output.push_str(line);
            continue;
        };
        let assignment = colon + 1 + relative_assignment;

        let mut type_start = colon + 1;
        while type_start < assignment && raw.as_bytes()[type_start].is_ascii_whitespace() {
            type_start += 1;
        }
        let mut type_end = assignment;
        while type_end > type_start && raw.as_bytes()[type_end - 1].is_ascii_whitespace() {
            type_end -= 1;
        }

        let type_text = &raw[type_start..type_end];
        let Some(replacement) =
            rewrite_hash_type(type_text, raw, &lines, line_index, assignment)
        else {
            output.push_str(line);
            continue;
        };

        output.push_str(&raw[..type_start]);
        output.push_str(&replacement);
        output.push_str(&raw[type_end..]);
        output.push_str(line_ending(line));
    }
    output
}

fn manifest_pairs(path: &Path) -> Result<Vec<[String; 2]>, String> {
    let data = fs::read(path).map_err(|error| format!("could not read manifest: {error}"))?;
    serde_json::from_slice(&data).map_err(|error| format!("invalid manifest: {error}"))
}

fn run(options: Options) -> Result<(), String> {
    // A caught panic should become a per-file fallback, not flood the console.
    std::panic::set_hook(Box::new(|_| {}));

    let manifest = options.manifest.as_ref().expect("manifest validated");
    let pairs = manifest_pairs(manifest)?;
    let directories = hash_directories(&options);

    let mut mapper = HashMapper::new();
    let bin_hash_count = load_bin_hashes(&mut mapper, &directories);

    // Preflight the entire batch to discover exactly which 64-bit FILE hashes
    // are needed. This avoids loading the multi-million-row WAD table into RAM:
    // only paths referenced by the current conversion are inserted into HashMapper.
    let mut file_hashes = HashSet::new();
    let mut wide_hash_values = HashSet::new();
    let mut preflight_errors = vec![None; pairs.len()];
    for (index, pair) in pairs.iter().enumerate() {
        match read_bin(Path::new(&pair[0])) {
            Ok(tree) => {
                for entry in &tree.entries {
                    for value in entry.fields.values() {
                        collect_bin_hashes(
                            value,
                            &mut file_hashes,
                            &mut wide_hash_values,
                        );
                    }
                }
                for patch in &tree.patches {
                    collect_bin_hashes(
                        &patch.value,
                        &mut file_hashes,
                        &mut wide_hash_values,
                    );
                }
            }
            Err(error) => preflight_errors[index] = Some(error),
        }
    }

    // A numeric u64 can be a HASH value or a FILE path. If both occur in this
    // batch, never teach the shared printer that value as a WAD path: that would
    // turn a Hash64 into a quoted string and lose its original type on export.
    let resolvable_file_hashes: HashSet<u64> = file_hashes
        .difference(&wide_hash_values)
        .copied()
        .collect();

    // Quartz's files.txt is a plain newline-separated list of paths. Add its
    // mappings before the WAD dictionary fallback, but only for referenced
    // FILE values that the normal BIN tables have not already resolved.
    let files_txt_count =
        register_files_txt(&mut mapper, &pairs, &resolvable_file_hashes);
    let unresolved_file_hashes: HashSet<u64> = resolvable_file_hashes
        .iter()
        .filter(|hash| mapper.get(**hash).is_none())
        .copied()
        .collect();
    let file_hash_count =
        resolve_file_hashes(&mut mapper, &directories, &unresolved_file_hashes);
    eprintln!(
        "RitoShark BIN-to-PY: {} BIN names, {} files.txt paths, {} WAD dictionary paths.",
        bin_hash_count, files_txt_count, file_hash_count
    );

    let mut successes = 0usize;
    let mut failures = 0usize;
    for (index, pair) in pairs.iter().enumerate() {
        if let Some(error) = &preflight_errors[index] {
            // The Python reader is more permissive with legacy BIN type tags.
            println!("ERR\t{index}\t{}", error.replace('\r', " ").replace('\n', " ").replace('\t', " "));
            failures += 1;
            continue;
        }

        let result = (|| -> Result<(), String> {
            let tree = read_bin(Path::new(&pair[0]))?;
            let rendered = catch_unwind(AssertUnwindSafe(|| bin::to_text(&tree, Some(&mapper))))
                .map_err(|_| "RitoShark text writer panicked".to_string())?;
            let rendered = ensure_linked_section(rendered);
            let rendered = annotate_hash64_types(rendered);
            let rendered = compact_empty_structs(rendered);
            let output = Path::new(&pair[1]);
            if let Some(parent) = output.parent().filter(|parent| !parent.as_os_str().is_empty()) {
                fs::create_dir_all(parent)
                    .map_err(|error| format!("could not create output directory: {error}"))?;
            }
            fs::write(output, rendered)
                .map_err(|error| format!("could not write output: {error}"))?;
            Ok(())
        })();

        match result {
            Ok(()) => {
                println!("OK\t{index}");
                successes += 1;
            }
            Err(error) => {
                println!("ERR\t{index}\t{}", error.replace(['\r', '\n', '\t'], " "));
                failures += 1;
            }
        }
    }

    eprintln!(
        "RitoShark BIN-to-PY: finished {successes} file(s), {failures} fallback(s)."
    );
    Ok(())
}



#[cfg(test)]
mod files_txt_tests {
    use super::register_files_txt;
    use ritoshark::hash::{xxh64, HashMapper};
    use std::collections::HashSet;
    use std::fs;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_mod_root() -> std::path::PathBuf {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("system clock")
            .as_nanos();
        std::env::temp_dir().join(format!(
            "ltmao-files-txt-{}-{nonce}",
            std::process::id()
        ))
    }

    #[test]
    fn reads_plain_path_lines_and_only_registers_referenced_file_hashes() {
        let root = temp_mod_root();
        let bin_path = root.join("data/characters/Rengar/skin0.bin");
        fs::create_dir_all(bin_path.parent().unwrap()).unwrap();
        fs::write(
            root.join("files.txt"),
            "assets/file1.anm\nassets/file2.anm\n\n",
        )
        .unwrap();

        let first = xxh64("assets/file1.anm");
        let second = xxh64("assets/file2.anm");
        let wanted = HashSet::from([first]);
        let pairs = vec![[
            bin_path.to_string_lossy().into_owned(),
            bin_path.with_extension("py").to_string_lossy().into_owned(),
        ]];
        let mut mapper = HashMapper::new();

        let count = register_files_txt(&mut mapper, &pairs, &wanted);

        assert_eq!(count, 1);
        assert!(mapper.get(first).is_some());
        assert!(mapper.get(second).is_none());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn files_txt_does_not_override_an_existing_hash_mapping() {
        let root = temp_mod_root();
        let bin_path = root.join("data/characters/Rengar/skin0.bin");
        fs::create_dir_all(bin_path.parent().unwrap()).unwrap();
        fs::write(root.join("files.txt"), "assets/file1.anm\n").unwrap();

        let hash = xxh64("assets/file1.anm");
        let wanted = HashSet::from([hash]);
        let pairs = vec![[
            bin_path.to_string_lossy().into_owned(),
            bin_path.with_extension("py").to_string_lossy().into_owned(),
        ]];
        let mut mapper = HashMapper::new();
        mapper.insert(hash, "known/from/dictionary.anm".to_string());

        let count = register_files_txt(&mut mapper, &pairs, &wanted);

        assert_eq!(count, 0);
        fs::remove_dir_all(root).unwrap();
    }
}

#[cfg(test)]
mod output_format_tests {
    use super::{annotate_hash64_types, compact_empty_structs};

    #[test]
    fn compacts_empty_top_level_and_nested_class_entries() {
        let input = concat!(
            "entries: map[hash,embed] = {\n",
            "    0x00654a5a = 0x6c87d653 {\n",
            "    }\n",
            "    0x79fd0c7a = ChampionRuneRecommendationsContext {\n",
            "    }\n",
            "    \"Characters/Rengar/Skins/Meta\" = SkinCharacterMetaDataProperties {\n",
            "    }\n",
            "    \"NotEmpty\" = SomeClass {\n",
            "        field: u32 = 1\n",
            "    }\n",
            "}\n",
        );
        let expected = concat!(
            "entries: map[hash,embed] = {\n",
            "    0x00654a5a = 0x6c87d653 {}\n",
            "    0x79fd0c7a = ChampionRuneRecommendationsContext {}\n",
            "    \"Characters/Rengar/Skins/Meta\" = SkinCharacterMetaDataProperties {}\n",
            "    \"NotEmpty\" = SomeClass {\n",
            "        field: u32 = 1\n",
            "    }\n",
            "}\n",
        );

        assert_eq!(compact_empty_structs(input.to_string()), expected);
    }

    #[test]
    fn does_not_collapse_empty_collection_blocks() {
        let input = concat!(
            "entries: map[hash,embed] = {\n",
            "}\n",
            "values: list[u32] = {\n",
            "}\n",
            "mapping: map[hash,hash] = {\n",
            "}\n",
        );

        assert_eq!(compact_empty_structs(input.to_string()), input);
    }

    #[test]
    fn annotates_scalar_hash64_without_changing_hash32_or_file() {
        let input = concat!(
            "name: hash = 0x7cd7ff8ac12ddfa8\n",
            "small: hash = 0x7cd7ff8a\n",
            "asset: file = 0x7cd7ff8ac12ddfa8\n",
        );
        let expected = concat!(
            "name: hash[u64] = 0x7cd7ff8ac12ddfa8\n",
            "small: hash = 0x7cd7ff8a\n",
            "asset: file = 0x7cd7ff8ac12ddfa8\n",
        );

        assert_eq!(annotate_hash64_types(input.to_string()), expected);
    }

    #[test]
    fn annotates_hash64_container_types_independently() {
        let input = concat!(
            "values: list[hash] = {\n",
            "    0x7cd7ff8ac12ddfa8\n",
            "}\n",
            "mapping: map[hash,hash] = {\n",
            "    0x7cd7ff8ac12ddfa8 = 0x0123456789abcdef\n",
            "}\n",
            "objects: map[hash,embed] = {\n",
            "    0x7cd7ff8ac12ddfa8 = SomeClass {\n",
            "        name: hash = 0x0123456789abcdef\n",
            "    }\n",
            "}\n",
            "maybe: option[hash] = {\n",
            "    0x0123456789abcdef\n",
            "}\n",
            "files: list[file] = {\n",
            "    0x0123456789abcdef\n",
            "}\n",
        );
        let expected = concat!(
            "values: list[hash[u64]] = {\n",
            "    0x7cd7ff8ac12ddfa8\n",
            "}\n",
            "mapping: map[hash[u64],hash[u64]] = {\n",
            "    0x7cd7ff8ac12ddfa8 = 0x0123456789abcdef\n",
            "}\n",
            "objects: map[hash[u64],embed] = {\n",
            "    0x7cd7ff8ac12ddfa8 = SomeClass {\n",
            "        name: hash[u64] = 0x0123456789abcdef\n",
            "    }\n",
            "}\n",
            "maybe: option[hash[u64]] = {\n",
            "    0x0123456789abcdef\n",
            "}\n",
            "files: list[file] = {\n",
            "    0x0123456789abcdef\n",
            "}\n",
        );

        assert_eq!(annotate_hash64_types(input.to_string()), expected);
    }
}

fn main() {
    match parse_args().and_then(run) {
        Ok(()) => {}
        Err(error) => {
            eprintln!("RitoShark BIN-to-PY error: {error}");
            std::process::exit(2);
        }
    }
}
