"""Build the OST Visualizer MSI from installer/ostvisualizer.json with WiX 6.
Writes the WiX source and its localization next to the package; --source-only
stops before running wix.
Usage: python tools/build_msi.py --staging DIST --output-dir DIR [--version X.Y]
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import errors
from tools.console import echo
from tools.executables import wix_executable

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "installer" / "ostvisualizer.json"
WIX_NAMESPACE = "http://wixtoolset.org/schemas/v4/wxs"
WXL_NAMESPACE = "http://wixtoolset.org/schemas/v4/wxl"
UI_EXTENSION = "WixToolset.UI.wixext"
CULTURE = "en-US"
ARCHITECTURES = ("x64", "arm64")
TARGET_ARCHITECTURE = "x64"
SCOPE_REGISTRY_ROOT = "HKMU"

PER_USER = "OstvPerUser"
PER_USER_CONDITION = "NOT ALLUSERS OR (ALLUSERS = 2 AND MSIINSTALLPERUSER = 1)"
MACHINE_FOLDER = "OSTV_MACHINE_INSTALLDIR"
USER_FOLDER = "OSTV_USER_INSTALLDIR"
MACHINE_CLASSES = "OSTV_MACHINE_CLASSES"
EXISTING_MACHINE = f"({MACHINE_FOLDER} OR {MACHINE_CLASSES})"
EXISTING_ANY = f"({MACHINE_FOLDER} OR {MACHINE_CLASSES} OR {USER_FOLDER})"
LICENSE_ACCEPTED = 'LicenseAccepted = "1"'
PER_MACHINE_CHOICE = 'WixAppFolder = "WixPerMachineFolder"'
PER_USER_CHOICE = 'WixAppFolder = "WixPerUserFolder"'
SCOPE_DIALOG = "OstvInstallScopeDlg"
MACHINE_PROGRAMS = "[%ProgramW6432]\\"

STOCK_DIALOGS = (
    "BrowseDlg",
    "CancelDlg",
    "DiskCostDlg",
    "ErrorDlg",
    "FatalError",
    "FilesInUse",
    "MsiRMFilesInUse",
    "PrepareDlg",
    "ProgressDlg",
    "ResumeDlg",
    "UserExit",
    "ExitDialog",
    "WelcomeDlg",
    "LicenseAgreementDlg",
    "InstallDirDlg",
    "VerifyReadyDlg",
    "MaintenanceWelcomeDlg",
    "MaintenanceTypeDlg",
)
TEXT_STYLES = (
    ("WixUI_Font_Normal", "8", False),
    ("WixUI_Font_Bigger", "12", False),
    ("WixUI_Font_Title", "9", True),
    ("WixUI_Font_Emphasized", "8", True),
)
SCOPE_STRINGS = {
    "InstallScopeDlgPerMachine": "per_machine_option",
    "InstallScopeDlgPerMachineDescription": "per_machine_description",
    "InstallScopeDlgPerUser": "per_user_option",
    "InstallScopeDlgPerUserDescription": "per_user_description",
}


def load_config(path=DEFAULT_CONFIG) -> dict:
    config = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    for entry in config["registry_entries"]:
        if entry["root"] != SCOPE_REGISTRY_ROOT:
            raise errors.msi_registry_root_does_not_follow_scope(
                entry["root"], entry["key"]
            )
    return config


def _element(parent, tag, **attributes):
    return ET.SubElement(
        parent,
        tag,
        {name: value for name, value in attributes.items() if value is not None},
    )


def _identifier(prefix: str, relative: str) -> str:
    digest = hashlib.sha1(relative.encode("utf-8"), usedforsecurity=False)
    return f"{prefix}{digest.hexdigest()[:24]}"


def _folder(config: dict, base: str) -> str:
    return f"{base}{config['installdir']}\\"


def _add_files(directory, staging: Path, folder: Path, group) -> None:
    for path in sorted(folder.iterdir(), key=lambda item: item.name.lower()):
        relative = path.relative_to(staging).as_posix()
        if path.is_dir():
            child = _element(
                directory,
                "Directory",
                Id=_identifier("dir", relative),
                Name=path.name,
            )
            _add_files(child, staging, path, group)
            continue
        component_id = _identifier("cmp", relative)
        component = _element(directory, "Component", Id=component_id)
        _element(
            component,
            "File",
            Id=_identifier("fil", relative),
            Name=path.name,
            Source=str(path),
            KeyPath="yes",
        )
        _element(group, "ComponentRef", Id=component_id)


def _registry_marker(component, key: str, name: str, kind: str, value: str) -> None:
    _element(
        component,
        "RegistryValue",
        Root=SCOPE_REGISTRY_ROOT,
        Key=key,
        Name=name,
        Type=kind,
        Value=value,
        KeyPath="yes",
    )


def _add_registry_entries(component, entries) -> None:
    for entry in entries:
        key = _element(component, "RegistryKey", Root=entry["root"], Key=entry["key"])
        _element(
            key,
            "RegistryValue",
            Name=entry.get("name"),
            Type=entry["type"],
            Value=entry["value"],
            KeyPath="yes" if entry.get("key_path") == "yes" else None,
        )


def _add_searches(package, marker_key: str, classes_key: str) -> None:
    for prop, root, key, name in (
        (MACHINE_FOLDER, "HKLM", marker_key, "InstallDir"),
        (USER_FOLDER, "HKCU", marker_key, "InstallDir"),
        (MACHINE_CLASSES, "HKLM", classes_key, None),
    ):
        search = _element(package, "Property", Id=prop, Secure="yes")
        _element(
            search,
            "RegistrySearch",
            Id=f"{prop}_search",
            Root=root,
            Key=key,
            Name=name,
            Type="raw",
            Bitness="always64",
        )


def _add_scope_actions(package, config: dict) -> None:
    texts = config["texts"]
    user_default = _folder(config, "[LocalAppDataFolder]Programs\\")
    _element(
        package,
        "SetProperty",
        Action="OstvMarkPerUser",
        Id=PER_USER,
        Value="1",
        After="AppSearch",
        Sequence="both",
        Condition=PER_USER_CONDITION,
    )
    previous = "OstvMarkPerUser"
    for action, value, condition in (
        (
            "OstvKeepUserFolder",
            f"[{USER_FOLDER}]",
            f"{PER_USER} AND {USER_FOLDER}",
        ),
        (
            "OstvKeepMachineFolder",
            f"[{MACHINE_FOLDER}]",
            f"NOT {PER_USER} AND {MACHINE_FOLDER}",
        ),
        ("OstvDefaultUserFolder", user_default, PER_USER),
    ):
        _element(
            package,
            "SetProperty",
            Action=action,
            Id="INSTALLDIR",
            Value=value,
            After=previous,
            Sequence="execute",
            Condition=f"NOT Installed AND NOT INSTALLDIR AND {condition}",
        )
        previous = action
    before_execute = "ProgressDlg"
    for action, prop, value in (
        ("OstvInstallOnlyForMe", "MSIINSTALLPERUSER", "1"),
        ("OstvInstallPerUser", "ALLUSERS", "2"),
    ):
        _element(
            package,
            "SetProperty",
            Action=action,
            Id=prop,
            Value=value,
            After=before_execute,
            Sequence="ui",
            Condition="NOT ALLUSERS",
        )
        before_execute = action
    refusals = (
        (
            "OstvRefuseBothScopes",
            texts["installed_for_both_scopes"],
            f"NOT Installed AND {USER_FOLDER} AND {EXISTING_MACHINE}",
            ("InstallUISequence", "InstallExecuteSequence"),
        ),
        (
            "OstvRefusePerUserBesideMachine",
            texts["installed_for_all_users"],
            f"NOT Installed AND {PER_USER} AND {EXISTING_MACHINE}",
            ("InstallExecuteSequence",),
        ),
        (
            "OstvRefusePerMachineBesideUser",
            texts["installed_for_current_user"],
            f"NOT Installed AND NOT {PER_USER} AND {USER_FOLDER}",
            ("InstallExecuteSequence",),
        ),
    )
    sequences = {}
    for action, message, condition, tables in refusals:
        _element(package, "CustomAction", Id=action, Error=message)
        for table in tables:
            if table not in sequences:
                sequences[table] = _element(package, table)
            after = "OstvMarkPerUser" if table == "InstallUISequence" else previous
            _element(
                sequences[table],
                "Custom",
                Action=action,
                After=after,
                Condition=condition,
            )
        previous = action
    _element(sequences["InstallUISequence"], "FindRelatedProducts", Suppress="yes")


def _publish(ui, dialog, control, *, order=None, condition=None, **target):
    _element(
        ui,
        "Publish",
        Dialog=dialog,
        Control=control,
        Order=None if order is None else str(order),
        Condition=condition,
        **target,
    )


def _add_scope_dialog(ui) -> None:
    dialog = _element(
        ui,
        "Dialog",
        Id=SCOPE_DIALOG,
        Width="370",
        Height="270",
        KeepModeless="yes",
        Title="!(loc.InstallScopeDlg_Title)",
    )

    def control(name, kind, x, y, width, height, **attributes):
        return _element(
            dialog,
            "Control",
            Id=name,
            Type=kind,
            X=str(x),
            Y=str(y),
            Width=str(width),
            Height=str(height),
            **attributes,
        )

    choice = control(
        "BothScopes", "RadioButtonGroup", 20, 55, 330, 120, Property="WixAppFolder"
    )
    buttons = _element(choice, "RadioButtonGroup", Property="WixAppFolder")
    for value, y, text in (
        ("WixPerUserFolder", "0", "InstallScopeDlgPerUser"),
        ("WixPerMachineFolder", "60", "InstallScopeDlgPerMachine"),
    ):
        _element(
            buttons,
            "RadioButton",
            Value=value,
            X="0",
            Y=y,
            Width="295",
            Height="16",
            Text=f"!(loc.{text})",
        )
    for name, x, text in (
        ("Back", 180, "WixUIBack"),
        ("Next", 236, "WixUINext"),
        ("Cancel", 304, "WixUICancel"),
    ):
        control(
            name,
            "PushButton",
            x,
            243,
            56,
            17,
            Default="yes" if name == "Next" else None,
            Cancel="yes" if name == "Cancel" else None,
            Text=f"!(loc.{text})",
        )
    control(
        "BannerBitmap",
        "Bitmap",
        0,
        0,
        370,
        44,
        TabSkip="no",
        Text="!(loc.InstallScopeDlgBannerBitmap)",
    )
    control("BannerLine", "Line", 0, 44, 373, 0)
    control("BottomLine", "Line", 0, 234, 373, 0)
    for name, x, y, width, height, transparent in (
        ("Title", 15, 6, 200, 15, "yes"),
        ("Description", 25, 23, 280, 20, "yes"),
        ("PerUserDescription", 33, 70, 300, 36, None),
        ("PerMachineDescription", 33, 131, 300, 36, None),
    ):
        control(
            name,
            "Text",
            x,
            y,
            width,
            height,
            Transparent=transparent,
            NoPrefix="yes",
            Text=f"!(loc.InstallScopeDlg{name})",
        )


def _add_user_interface(package, config: dict) -> None:
    ui = _element(package, "UI", Id="OstvInstallScopeUI")
    for style, size, bold in TEXT_STYLES:
        _element(
            ui,
            "TextStyle",
            Id=style,
            FaceName="Tahoma",
            Size=size,
            Bold="yes" if bold else None,
        )
    _element(ui, "Property", Id="DefaultUIFont", Value="WixUI_Font_Normal")
    for dialog in STOCK_DIALOGS:
        _element(ui, "DialogRef", Id=dialog)
    _add_scope_dialog(ui)

    machine_default = _folder(config, MACHINE_PROGRAMS)
    user_default = _folder(config, "[LocalAppDataFolder]Programs\\")
    keep_machine = f"{LICENSE_ACCEPTED} AND {EXISTING_MACHINE}"
    keep_user = f"{LICENSE_ACCEPTED} AND {USER_FOLDER} AND NOT {EXISTING_MACHINE}"

    _publish(ui, "ExitDialog", "Finish", order=999, Event="EndDialog", Value="Return")
    _publish(
        ui,
        "WelcomeDlg",
        "Next",
        condition="NOT Installed",
        Event="NewDialog",
        Value="LicenseAgreementDlg",
    )
    _publish(
        ui,
        "WelcomeDlg",
        "Next",
        condition="Installed AND PATCH",
        Event="NewDialog",
        Value="VerifyReadyDlg",
    )
    _publish(ui, "LicenseAgreementDlg", "Back", Event="NewDialog", Value="WelcomeDlg")
    for order, (condition, target) in enumerate(
        (
            (keep_machine, {"Property": "ALLUSERS", "Value": "1"}),
            (keep_machine, {"Property": "MSIINSTALLPERUSER", "Value": "{}"}),
            (
                f"{keep_machine} AND {MACHINE_FOLDER}",
                {"Property": "INSTALLDIR", "Value": f"[{MACHINE_FOLDER}]"},
            ),
            (keep_user, {"Property": "ALLUSERS", "Value": "{}"}),
            (keep_user, {"Property": "MSIINSTALLPERUSER", "Value": "{}"}),
            (keep_user, {"Property": "INSTALLDIR", "Value": f"[{USER_FOLDER}]"}),
            (
                f"{LICENSE_ACCEPTED} AND {EXISTING_ANY}",
                {"Event": "SetTargetPath", "Value": "[WIXUI_INSTALLDIR]"},
            ),
            (
                f"{LICENSE_ACCEPTED} AND {EXISTING_ANY}",
                {"Event": "NewDialog", "Value": "VerifyReadyDlg"},
            ),
            (
                f"{LICENSE_ACCEPTED} AND NOT {EXISTING_ANY}",
                {"Event": "NewDialog", "Value": SCOPE_DIALOG},
            ),
        ),
        start=1,
    ):
        _publish(
            ui,
            "LicenseAgreementDlg",
            "Next",
            order=order,
            condition=condition,
            **target,
        )

    _publish(ui, SCOPE_DIALOG, "Cancel", Event="SpawnDialog", Value="CancelDlg")
    _publish(ui, SCOPE_DIALOG, "Back", Event="NewDialog", Value="LicenseAgreementDlg")
    for order, (condition, target) in enumerate(
        (
            (PER_MACHINE_CHOICE, {"Property": "ALLUSERS", "Value": "1"}),
            (PER_USER_CHOICE, {"Property": "ALLUSERS", "Value": "{}"}),
            ("1", {"Property": "MSIINSTALLPERUSER", "Value": "{}"}),
            (PER_MACHINE_CHOICE, {"Property": "INSTALLDIR", "Value": machine_default}),
            (PER_USER_CHOICE, {"Property": "INSTALLDIR", "Value": user_default}),
            ("1", {"Event": "NewDialog", "Value": "InstallDirDlg"}),
        ),
        start=1,
    ):
        _publish(ui, SCOPE_DIALOG, "Next", order=order, condition=condition, **target)

    _publish(ui, "InstallDirDlg", "Back", Event="NewDialog", Value=SCOPE_DIALOG)
    _publish(
        ui,
        "InstallDirDlg",
        "Next",
        order=1,
        Event="CheckTargetPath",
        Value="[WIXUI_INSTALLDIR]",
    )
    _publish(
        ui,
        "InstallDirDlg",
        "Next",
        order=3,
        Event="SetTargetPath",
        Value="[WIXUI_INSTALLDIR]",
    )
    _publish(
        ui, "InstallDirDlg", "Next", order=4, Event="NewDialog", Value="VerifyReadyDlg"
    )
    _publish(
        ui,
        "InstallDirDlg",
        "ChangeFolder",
        order=1,
        Property="_BrowseProperty",
        Value="[WIXUI_INSTALLDIR]",
    )
    _publish(
        ui,
        "InstallDirDlg",
        "ChangeFolder",
        order=2,
        Event="SpawnDialog",
        Value="BrowseDlg",
    )
    _publish(
        ui,
        "BrowseDlg",
        "OK",
        order=1,
        Event="CheckTargetPath",
        Value="[WIXUI_INSTALLDIR]",
    )
    _publish(
        ui, "BrowseDlg", "OK", order=3, Event="SetTargetPath", Value="[_BrowseProperty]"
    )
    _publish(ui, "BrowseDlg", "OK", order=4, Event="EndDialog", Value="Return")
    for order, condition, dialog in (
        (1, f"NOT Installed AND NOT {EXISTING_ANY}", "InstallDirDlg"),
        (1, f"NOT Installed AND {EXISTING_ANY}", "LicenseAgreementDlg"),
        (2, "Installed AND NOT PATCH", "MaintenanceTypeDlg"),
        (2, "Installed AND PATCH", "WelcomeDlg"),
    ):
        _publish(
            ui,
            "VerifyReadyDlg",
            "Back",
            order=order,
            condition=condition,
            Event="NewDialog",
            Value=dialog,
        )
    _publish(
        ui,
        "MaintenanceWelcomeDlg",
        "Next",
        Event="NewDialog",
        Value="MaintenanceTypeDlg",
    )
    for control, dialog in (
        ("RepairButton", "VerifyReadyDlg"),
        ("RemoveButton", "VerifyReadyDlg"),
        ("Back", "MaintenanceWelcomeDlg"),
    ):
        _publish(ui, "MaintenanceTypeDlg", control, Event="NewDialog", Value=dialog)
    _element(package, "UIRef", Id="WixUI_Common")


def _add_shortcut(package, config: dict, directory: str, name: str, target: str):
    standard = _element(package, "StandardDirectory", Id=directory)
    component_id = f"Ostv{name}"
    component = _element(standard, "Component", Id=component_id)
    _element(
        component,
        "Shortcut",
        Id=f"Ostv{name}Link",
        Name=config["product_name"],
        Description=config["comments"],
        Target=f"[INSTALLDIR]{target}",
        WorkingDirectory="INSTALLDIR",
    )
    _registry_marker(component, config["registry_key"], name, "integer", "1")
    return component_id


def generate_package(
    config: dict, staging, *, license_file, version: str | None = None
) -> tuple[str, str]:
    staging = Path(staging).resolve()
    main_executable = staging / config["main_executable"]
    if not main_executable.is_file():
        raise errors.msi_staging_has_no_main_executable(main_executable)
    version = version or config["version"]
    marker_key = config["registry_key"]

    root = ET.Element("Wix", {"xmlns": WIX_NAMESPACE})
    package = _element(
        root,
        "Package",
        Name=config["product_name"],
        Manufacturer=config["manufacturer"],
        Version=version,
        UpgradeCode=config["upgrade_guid"],
        Language="1033",
        Codepage="1252",
        Scope="perMachine",
    )
    _element(
        package,
        "SummaryInformation",
        Keywords="Installer",
        Description=f"{config['name']} {version} installer",
        Manufacturer=config["manufacturer"],
    )
    _element(package, "MajorUpgrade", **config["major_upgrade"])
    _element(
        package,
        "MediaTemplate",
        EmbedCab="yes",
        CabinetTemplate=f"{config['name_base']}{{0}}.cab",
    )
    icon = staging / config["addremove_icon"]
    _element(package, "Icon", Id="addremoveicon.ico", SourceFile=str(icon))
    for prop, value in (
        ("ARPPRODUCTICON", "addremoveicon.ico"),
        ("ARPNOMODIFY", "1"),
        ("WIXUI_INSTALLDIR", "INSTALLDIR"),
        ("WixAppFolder", "WixPerMachineFolder"),
    ):
        _element(package, "Property", Id=prop, Value=value)
    _element(package, "Property", Id="INSTALLDIR", Secure="yes")
    for variable, value in (("WixUILicenseRtf", str(Path(license_file).resolve())),):
        _element(package, "WixVariable", Id=variable, Value=value)
    classes_key = next(
        entry["key"]
        for entry in config["registry_entries"]
        if entry["key"].endswith("\\shell\\open\\command")
    )
    _add_searches(package, marker_key, classes_key)
    _add_scope_actions(package, config)
    _add_user_interface(package, config)

    program_files = _element(package, "StandardDirectory", Id="ProgramFiles64Folder")
    install_dir = _element(
        program_files, "Directory", Id="INSTALLDIR", Name=config["installdir"]
    )
    files = _element(package, "ComponentGroup", Id="OstvApplicationFiles")
    _add_files(install_dir, staging, staging, files)

    marker = _element(install_dir, "Component", Id="OstvInstallMarker")
    _registry_marker(marker, marker_key, "InstallDir", "string", "[INSTALLDIR]")
    associations = _element(install_dir, "Component", Id="OstvFileAssociations")
    _add_registry_entries(associations, config["registry_entries"])
    components = ["OstvInstallMarker", "OstvFileAssociations"]
    for component_id, system, condition in (
        ("OstvPathForAllUsers", "yes", f"NOT {PER_USER}"),
        ("OstvPathForCurrentUser", "no", PER_USER),
    ):
        component = _element(
            install_dir, "Component", Id=component_id, Condition=condition
        )
        _element(
            component,
            "Environment",
            Id=f"{component_id}Entry",
            Name="PATH",
            Part="last",
            System=system,
            Action="set",
            Value="[INSTALLDIR]",
        )
        _registry_marker(component, marker_key, component_id, "integer", "1")
        components.append(component_id)

    for directory, name, key in (
        ("ProgramMenuFolder", "StartMenuShortcut", "startmenu_shortcut"),
        ("DesktopFolder", "DesktopShortcut", "desktop_shortcut"),
    ):
        if config.get(key):
            components.append(
                _add_shortcut(package, config, directory, name, config[key])
            )

    feature_config = config["feature"]
    feature = _element(
        package,
        "Feature",
        Id="Complete",
        Title=feature_config["title"],
        Description=feature_config["description"],
        Level="1",
        AllowAbsent="no",
        AllowAdvertise="no",
        Display="hidden",
    )
    _element(feature, "ComponentGroupRef", Id="OstvApplicationFiles")
    for component_id in components:
        _element(feature, "ComponentRef", Id=component_id)

    ET.indent(root, space="  ")
    source = ET.tostring(root, encoding="unicode", xml_declaration=True)
    return source + "\n", _localization(config)


def _localization(config: dict) -> str:
    root = ET.Element("WixLocalization", {"xmlns": WXL_NAMESPACE, "Culture": CULTURE})
    for string_id, key in SCOPE_STRINGS.items():
        _element(root, "String", Id=string_id, Value=config["texts"][key])
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def package_name(
    config: dict, version: str | None = None, architecture: str | None = None
) -> str:
    architecture = TARGET_ARCHITECTURE if architecture is None else architecture
    if architecture not in ARCHITECTURES:
        raise errors.msi_architecture_is_not_supported(architecture, ARCHITECTURES)
    product = re.sub(r"[^\w.-]", "", config["product_name"]).strip("._-")
    if not product:
        raise errors.msi_product_name_gives_no_file_name(config["product_name"])
    return f"{product}-v{version or config['version']}-windows-{architecture}.msi"


def wix_arguments(
    wix: str, *, source, localization, output, ui_extension: str = UI_EXTENSION
) -> list[str]:
    return [
        wix,
        "build",
        "-ext",
        ui_extension,
        "-arch",
        TARGET_ARCHITECTURE,
        "-culture",
        CULTURE,
        "-loc",
        str(localization),
        "-out",
        str(output),
        str(source),
    ]


def build(
    staging,
    output_dir,
    *,
    config_path=DEFAULT_CONFIG,
    version: str | None = None,
    source_only: bool = False,
    wix: str | None = None,
    ui_extension: str = UI_EXTENSION,
    env=None,
):
    config_path = Path(config_path)
    config = load_config(config_path)
    license_file = config_path.parent / config["license_file"]
    source, localization = generate_package(
        config, staging, license_file=license_file, version=version
    )
    output_dir = Path(output_dir).absolute()
    output_dir.mkdir(parents=True, exist_ok=True)
    source_path = output_dir / f"{config['name_base']}.wxs"
    localization_path = output_dir / f"{config['name_base']}.{CULTURE}.wxl"
    source_path.write_text(source, encoding="utf-8")
    localization_path.write_text(localization, encoding="utf-8")
    output = output_dir / package_name(config, version)
    if source_only:
        return output
    subprocess.run(
        wix_arguments(
            wix or wix_executable(),
            source=source_path,
            localization=localization_path,
            output=output,
            ui_extension=ui_extension,
        ),
        check=True,
        cwd=output_dir,
        env=env,
    )
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--staging", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--version")
    parser.add_argument("--source-only", action="store_true")
    args = parser.parse_args(argv)
    output = build(
        args.staging,
        args.output_dir,
        config_path=args.config,
        version=args.version,
        source_only=args.source_only,
    )
    echo(str(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
