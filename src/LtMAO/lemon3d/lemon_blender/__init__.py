from ... import lepath
import os.path, os, userpaths

def set_startup_py(blender_path, ltmao_path):
    # get info
    version = os.path.basename(blender_path)
    appdata = userpaths.get_appdata()
    # set up data
    startup_py_path = f'{appdata}/Roaming/Blender Foundation/Blender/{version}/scripts/startup/lemon3d_startup.py'
    ltmao_root = os.path.abspath(ltmao_path)
    startup_py_data = f"""
import os
import sys

LTMAO_ROOT = {ltmao_root!r}


def register():
    python_version = sys.version_info[:2]
    host_binding_directories = {{
        (3, 11): os.path.join(
            LTMAO_ROOT, "res", "tools", "lemon3d", "fbx_bindings", "blender-5.0"
        ),
        (3, 13): os.path.join(
            LTMAO_ROOT, "res", "tools", "lemon3d", "fbx_bindings", "blender-5.1"
        ),
    }}

    if python_version == (3, 14):
        # A Blender build using CPython 3.14 can use LtMAO's matching FBX
        # extension and the rest of the embedded Python package set.
        site_packages = os.path.join(
            LTMAO_ROOT, "cpy", "Lib", "site-packages"
        )
        if not os.path.isdir(site_packages):
            raise RuntimeError(
                "LtMAO's embedded runtime site-packages directory is missing: "
                + site_packages
            )
        sys.path.append(site_packages)
    else:
        # Older Blender hosts must not see unrelated CPython 3.14 native
        # extensions. Add only the FBX adapter built for their own ABI.
        host_binding_directory = host_binding_directories.get(python_version)
        if host_binding_directory is None:
            raise RuntimeError(
                "Lemon3D FBX integration does not have a binding for Blender's "
                "Python " + ".".join(map(str, python_version))
            )
        if not os.path.isdir(host_binding_directory):
            raise RuntimeError(
                "The FBX binding for this Blender Python version is missing: "
                + host_binding_directory
            )
        sys.path.append(host_binding_directory)

    sys.path.append(os.path.join(LTMAO_ROOT, "src"))


def unregister():
    pass


if __name__ == "__main__":
    register()
"""

    # write data
    os.makedirs(os.path.dirname(startup_py_path), exist_ok=True)
    with open(startup_py_path, 'w+') as f:
        f.write(startup_py_data)