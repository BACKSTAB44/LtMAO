use std::fs::{self, File, OpenOptions};
use std::io::BufReader;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use camino::Utf8PathBuf;
use ltk_mod_project::modpkg::{ModpkgFormat, ModpkgImporter};
use ltk_mod_project::{PackageFormat, ProjectImporter, ProjectPacker};

const MODPKG_MARKER: &str = ".modpkg-origin.json";

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 3 {
        eprintln!("Usage: modpkg_helper.exe <pack|unpack> <folder-or-modpkg>");
        std::process::exit(2);
    }

    let path = PathBuf::from(&args[2]);
    let result = match args[1].as_str() {
        "pack" => pack_modpkg(&path),
        "unpack" => unpack_modpkg(&path),
        other => Err(format!("unknown operation: {other}")),
    };

    match result {
        Ok(message) => println!("{message}"),
        Err(error) => {
            eprintln!("{error}");
            std::process::exit(1);
        }
    }
}

fn unpack_modpkg(archive_path: &Path) -> Result<String, String> {
    if !archive_path.is_file()
        || !archive_path
            .extension()
            .and_then(|extension| extension.to_str())
            .is_some_and(|extension| extension.eq_ignore_ascii_case("modpkg"))
    {
        return Err(format!("{} is not an existing .modpkg file", archive_path.display()));
    }

    let file = File::open(archive_path).map_err(|e| e.to_string())?;
    let parent = archive_path.parent().unwrap_or_else(|| Path::new("."));
    let out_dir = unique_dir(parent, &format!("_{}", file_stem(archive_path)));
    let out_utf8 = Utf8PathBuf::from_path_buf(out_dir.clone())
        .map_err(|p| format!("output path is not UTF-8: {}", p.display()))?;

    let project = match ProjectImporter::new(out_utf8)
        .import(ModpkgImporter::new(BufReader::new(file)))
    {
        Ok(project) => project,
        Err(error) => {
            let _ = fs::remove_dir_all(&out_dir);
            return Err(format!("failed to unpack modpkg: {error}"));
        }
    };

    if let Err(error) = restore_game_data(archive_path, &out_dir) {
        let _ = fs::remove_dir_all(&out_dir);
        return Err(error);
    }

    let origin = serde_json::json!({ "archive_name": file_name(archive_path) });
    let marker = match serde_json::to_string_pretty(&origin) {
        Ok(value) => value,
        Err(error) => {
            let _ = fs::remove_dir_all(&out_dir);
            return Err(error.to_string());
        }
    };
    if let Err(error) = fs::write(out_dir.join(MODPKG_MARKER), marker) {
        let _ = fs::remove_dir_all(&out_dir);
        return Err(error.to_string());
    }

    // Make unnamed 16-hex chunks recognizable without changing their hash identity:
    // "0123456789abcdef.dds" still packs back to the same chunk hash.
    let mut content_files = Vec::new();
    if let Err(error) = walk_all(&out_dir.join(ltk_mod_project::CONTENT_DIR_NAME), &mut content_files) {
        let _ = fs::remove_dir_all(&out_dir);
        return Err(error);
    }
    let extracted = content_files.len();
    for file in content_files {
        let Some(stem) = file.file_name().and_then(|name| name.to_str()) else {
            continue;
        };
        if stem.len() != 16 || !stem.bytes().all(|byte| byte.is_ascii_hexdigit()) {
            continue;
        }
        let Ok(bytes) = fs::read(&file) else {
            continue;
        };
        let Some(extension) =
            ltk_file::LeagueFileKind::identify_from_bytes(&bytes).extension()
        else {
            continue;
        };
        let renamed = file.with_extension(extension);
        if !renamed.exists() {
            let _ = fs::rename(&file, renamed);
        }
    }

    Ok(format!(
        "{} -> {}/ ({extracted} files, {} layer(s))",
        file_name(archive_path),
        file_name(&out_dir),
        project.layers.len()
    ))
}

fn pack_modpkg(project_dir: &Path) -> Result<String, String> {
    if !project_dir.is_dir() {
        return Err(format!("{} is not a folder", project_dir.display()));
    }
    if !project_dir.join("mod.config.json").is_file()
        && !project_dir.join("mod.config.toml").is_file()
    {
        return Err(format!(
            "no mod.config.json or mod.config.toml inside {}",
            project_dir.display()
        ));
    }

    let project_utf8 = Utf8PathBuf::from_path_buf(project_dir.to_path_buf())
        .map_err(|p| format!("project path is not UTF-8: {}", p.display()))?;
    let packer = ProjectPacker::from_dir(project_utf8)
        .map_err(|e| format!("could not read mod project: {e}"))?;

    let marker_name = read_origin_name(project_dir)?;
    let restore_original_name = marker_name.is_some();
    let archive_name = marker_name.unwrap_or_else(|| {
        packer.project().package_file_name(None, PackageFormat::Modpkg)
    });
    validate_archive_name(&archive_name)?;

    let parent = project_dir.parent().unwrap_or_else(|| Path::new("."));
    let output_path = if restore_original_name {
        parent.join(&archive_name)
    } else {
        unique_file(parent, &archive_name)
    };
    let temporary_path = unique_temp_path(&output_path, "pack");

    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temporary_path)
        .map_err(|e| format!("could not create temporary package: {e}"))?;

    if let Err(error) = packer.pack(ModpkgFormat::new(file)) {
        let _ = fs::remove_file(&temporary_path);
        return Err(format!("failed to pack mod project: {error}"));
    }

    let chunks = {
        let file = File::open(&temporary_path).map_err(|e| e.to_string())?;
        match ltk_modpkg::Modpkg::mount_from_reader(BufReader::new(file)) {
            Ok(package) => package.chunks().len(),
            Err(error) => {
                let _ = fs::remove_file(&temporary_path);
                return Err(format!("rebuilt modpkg failed verification: {error}"));
            }
        }
    };

    if let Err(error) = replace_file_safely(&temporary_path, &output_path) {
        let _ = fs::remove_file(&temporary_path);
        return Err(error);
    }

    Ok(format!(
        "{}/ -> {} ({chunks} chunks)",
        file_name(project_dir),
        file_name(&output_path)
    ))
}

fn restore_game_data(archive: &Path, project: &Path) -> Result<(), String> {
    let file = File::open(archive).map_err(|e| e.to_string())?;
    let mut package =
        ltk_modpkg::Modpkg::mount_from_reader(file).map_err(|e| e.to_string())?;
    let bytes = package
        .load_chunk_decompressed_by_path("_meta_/info.msgpack", None)
        .map_err(|e| e.to_string())?;
    let metadata: serde_json::Value =
        rmp_serde::from_slice(&bytes).map_err(|e| e.to_string())?;

    for layer in metadata["layers"].as_array().into_iter().flatten() {
        let Some(name) = layer["name"].as_str() else {
            continue;
        };
        if name.is_empty()
            || !name
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || byte == b'-' || byte == b'_')
        {
            return Err(format!("invalid declaration layer: {name}"));
        }

        let directory = project.join("content").join(name);
        if ltk_game_data::MANIFEST_NAMES
            .iter()
            .any(|manifest| directory.join(manifest).is_file())
        {
            continue;
        }

        let Some(value) = layer.get("game_data").filter(|value| !value.is_null()) else {
            continue;
        };
        let document: ltk_game_data::DeclarationDocument =
            serde_json::from_value(value.clone())
                .map_err(|e| format!("{name}: {e}"))?;
        let manifest = document
            .parse()
            .and_then(|declarations| declarations.manifest_json())
            .map_err(|e| format!("{name}: {e}"))?;
        fs::create_dir_all(&directory).map_err(|e| e.to_string())?;
        fs::write(directory.join("game_data.json"), manifest).map_err(|e| e.to_string())?;
    }
    Ok(())
}

fn read_origin_name(project_dir: &Path) -> Result<Option<String>, String> {
    let marker = project_dir.join(MODPKG_MARKER);
    if !marker.is_file() {
        return Ok(None);
    }
    let text = fs::read_to_string(&marker).map_err(|e| e.to_string())?;
    let value: serde_json::Value =
        serde_json::from_str(&text).map_err(|e| format!("{MODPKG_MARKER} is invalid: {e}"))?;
    let name = value
        .get("archive_name")
        .and_then(|entry| entry.as_str())
        .ok_or_else(|| format!("{MODPKG_MARKER} has no archive_name"))?;
    Ok(Some(name.to_string()))
}

fn validate_archive_name(name: &str) -> Result<(), String> {
    let path = Path::new(name);
    if name.trim().is_empty()
        || path.file_name().and_then(|part| part.to_str()) != Some(name)
        || !path
            .extension()
            .and_then(|extension| extension.to_str())
            .is_some_and(|extension| extension.eq_ignore_ascii_case("modpkg"))
    {
        return Err(format!("invalid modpkg output name: {name:?}"));
    }
    Ok(())
}

fn replace_file_safely(temporary: &Path, output: &Path) -> Result<(), String> {
    if !output.exists() {
        return fs::rename(temporary, output).map_err(|e| e.to_string());
    }

    // Windows rename does not replace an existing file. Move it aside only after
    // the new package has been built and verified, and restore it if installation fails.
    let backup = unique_temp_path(output, "backup");
    fs::rename(output, &backup)
        .map_err(|e| format!("could not move existing package out of the way: {e}"))?;

    match fs::rename(temporary, output) {
        Ok(()) => {
            let _ = fs::remove_file(backup);
            Ok(())
        }
        Err(error) => {
            let restore = fs::rename(&backup, output);
            match restore {
                Ok(()) => Err(format!("could not install rebuilt package: {error}")),
                Err(restore_error) => Err(format!(
                    "could not install rebuilt package: {error}; also failed to restore the original: {restore_error}. Original is at {}",
                    backup.display()
                )),
            }
        }
    }
}

fn unique_temp_path(target: &Path, purpose: &str) -> PathBuf {
    let parent = target.parent().unwrap_or_else(|| Path::new("."));
    let name = target.file_name().and_then(|part| part.to_str()).unwrap_or("modpkg");
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or_default();
    parent.join(format!(".{name}.{purpose}.{}.{}.tmp", std::process::id(), stamp))
}

fn unique_file(parent: &Path, file_name: &str) -> PathBuf {
    let first = parent.join(file_name);
    if !first.exists() {
        return first;
    }
    let path = Path::new(file_name);
    let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or("mod");
    let extension = path.extension().and_then(|s| s.to_str()).unwrap_or("modpkg");
    for index in 2..1000 {
        let candidate = parent.join(format!("{stem} ({index}).{extension}"));
        if !candidate.exists() {
            return candidate;
        }
    }
    first
}

fn unique_dir(parent: &Path, stem: &str) -> PathBuf {
    let first = parent.join(stem);
    if !first.exists() {
        return first;
    }
    for index in 2..1000 {
        let candidate = parent.join(format!("{stem} ({index})"));
        if !candidate.exists() {
            return candidate;
        }
    }
    first
}

fn walk_all(directory: &Path, output: &mut Vec<PathBuf>) -> Result<(), String> {
    let entries = fs::read_dir(directory).map_err(|e| format!("{}: {e}", directory.display()))?;
    for entry in entries {
        let path = entry.map_err(|e| e.to_string())?.path();
        if path.is_dir() {
            walk_all(&path, output)?;
        } else if path.is_file() {
            output.push(path);
        }
    }
    Ok(())
}

fn file_name(path: &Path) -> String {
    path.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_else(|| path.display().to_string())
}

fn file_stem(path: &Path) -> String {
    path.file_stem()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_else(|| "mod".to_owned())
}
