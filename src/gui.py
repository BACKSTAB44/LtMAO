import os
import sys


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_winlt_admin_action(action):
    import ctypes
    import traceback

    from LtMAO import setting, winLT

    try:
        os.chdir(ROOT_DIR)
        setting.init()

        if action == 'set':
            for shell_id, commands in winLT.Context.submenus.items():
                for command_id in commands:
                    commands[command_id] = setting.get(
                        f'winLT.{shell_id}.{command_id}', True
                    )
            theme_name = setting.get('qtGUI.theme_name', 'raora')
            icon_file = os.path.join(
                ROOT_DIR, 'res', 'themes', theme_name, 'appicon.ico'
            )
            winLT.Context.create_contexts(icon_file)
            message = 'LtMAO Explorer context menus were installed successfully.'
            title = 'LtMAO — Explorer contexts installed'
            icon = 0x40
        elif action == 'remove':
            winLT.Context.remove_contexts()
            message = 'LtMAO Explorer context menus were removed successfully.'
            title = 'LtMAO — Explorer contexts removed'
            icon = 0x40
        else:
            raise ValueError(f'Unknown Explorer context action: {action}')

    except Exception as error:
        details = traceback.format_exc()
        message = f'Could not update Explorer context menus.\n\n{error}\n\n{details[-1800:]}'
        title = 'LtMAO — Explorer context error'
        icon = 0x10

    ctypes.windll.user32.MessageBoxW(None, message, title, icon)


if __name__ == '__main__':
    os.chdir(ROOT_DIR)

    if len(sys.argv) > 1 and sys.argv[1] == '--winlt-set':
        run_winlt_admin_action('set')
        raise SystemExit(0)
    if len(sys.argv) > 1 and sys.argv[1] == '--winlt-remove':
        run_winlt_admin_action('remove')
        raise SystemExit(0)

    from LtMAO import qtGUI
    qtGUI.show()
