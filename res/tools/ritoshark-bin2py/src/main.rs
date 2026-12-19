use ritoshark::bin::{self, Bin, BinValue};
use ritoshark::hash::HashMapper;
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

fn collect_file_hashes(value: &BinValue, hashes: &mut HashSet<u64>) {
    match value {
        BinValue::File(hash) if *hash != 0 => {
            hashes.insert(*hash);
        }
        BinValue::List { items, .. } => {
            for item in items {
                collect_file_hashes(item, hashes);
            }
        }
        BinValue::Map { entries, .. } => {
            for (key, value) in entries {
                collect_file_hashes(key, hashes);
                collect_file_hashes(value, hashes);
            }
        }
        BinValue::Pointer { fields, .. } | BinValue::Embed { fields, .. } => {
            for value in fields.values() {
                collect_file_hashes(value, hashes);
            }
        }
        BinValue::Option { value: Some(value), .. } => {
            collect_file_hashes(value, hashes);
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
    let mut preflight_errors = vec![None; pairs.len()];
    for (index, pair) in pairs.iter().enumerate() {
        match read_bin(Path::new(&pair[0])) {
            Ok(tree) => {
                for entry in &tree.entries {
                    for value in entry.fields.values() {
                        collect_file_hashes(value, &mut file_hashes);
                    }
                }
                for patch in &tree.patches {
                    collect_file_hashes(&patch.value, &mut file_hashes);
                }
            }
            Err(error) => preflight_errors[index] = Some(error),
        }
    }

    let file_hash_count = resolve_file_hashes(&mut mapper, &directories, &file_hashes);
    eprintln!(
        "RitoShark BIN-to-PY: {} BIN names, {} referenced FILE paths.",
        bin_hash_count, file_hash_count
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

fn main() {
    match parse_args().and_then(run) {
        Ok(()) => {}
        Err(error) => {
            eprintln!("RitoShark BIN-to-PY error: {error}");
            std::process::exit(2);
        }
    }
}
