#!/usr/bin/env python3
"""
Configures generated Android scaffolding for SmartLink Offline:
1. Adds all required Nearby Connections / Wi-Fi Direct / BLE / Storage permissions to AndroidManifest.xml.
2. Sets app label to "SmartLink Offline".
3. Ensures minSdk >= 21 in android/app/build.gradle or build.gradle.kts.
"""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
GRADLE_GROOVY = ROOT / "android" / "app" / "build.gradle"
GRADLE_KTS = ROOT / "android" / "app" / "build.gradle.kts"

PERMISSIONS_BLOCK = """
    <!-- Nearby Connections & Offline Wi-Fi Direct / Bluetooth permissions (Android 10 - 14+) -->
    <uses-permission android:name="android.permission.BLUETOOTH" android:maxSdkVersion="30" />
    <uses-permission android:name="android.permission.BLUETOOTH_ADMIN" android:maxSdkVersion="30" />
    <uses-permission android:name="android.permission.BLUETOOTH_ADVERTISE" />
    <uses-permission android:name="android.permission.BLUETOOTH_CONNECT" />
    <uses-permission android:name="android.permission.BLUETOOTH_SCAN" android:usesPermissionFlags="neverForLocation" />
    <uses-permission android:name="android.permission.ACCESS_WIFI_STATE" />
    <uses-permission android:name="android.permission.CHANGE_WIFI_STATE" />
    <uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION" />
    <uses-permission android:name="android.permission.ACCESS_FINE_LOCATION" />
    <uses-permission android:name="android.permission.NEARBY_WIFI_DEVICES" />
    <uses-permission android:name="android.permission.READ_EXTERNAL_STORAGE" android:maxSdkVersion="32" />
    <uses-permission android:name="android.permission.WRITE_EXTERNAL_STORAGE" android:maxSdkVersion="29" />
    <uses-permission android:name="android.permission.READ_MEDIA_IMAGES" />
    <uses-permission android:name="android.permission.READ_MEDIA_VIDEO" />
"""


def patch_manifest() -> None:
    text = MANIFEST.read_text(encoding="utf-8")
    if "NEARBY_WIFI_DEVICES" not in text:
        text = re.sub(
            r"(<manifest[^>]*>)",
            r"\1" + PERMISSIONS_BLOCK,
            text,
            count=1,
        )
    text = re.sub(
        r'android:label="[^"]*"',
        'android:label="SmartLink Offline"',
        text,
        count=1,
    )
    MANIFEST.write_text(text, encoding="utf-8")
    print(f"[OK] Patched {MANIFEST}")


def patch_gradle() -> None:
    target = GRADLE_KTS if GRADLE_KTS.is_file() else GRADLE_GROOVY
    if not target.is_file():
        raise FileNotFoundError("Could not find android/app/build.gradle(.kts)")
    text = target.read_text(encoding="utf-8")
    # Ensure minSdk is at least 21 (required by nearby_connections & AndroidX)
    text = re.sub(r"minSdk\s*=\s*flutter\.minSdkVersion", "minSdk = 21", text)
    text = re.sub(r"minSdkVersion\s+flutter\.minSdkVersion", "minSdkVersion 21", text)
    text = re.sub(r"minSdk\s+flutter\.minSdkVersion", "minSdk 21", text)
    target.write_text(text, encoding="utf-8")
    print(f"[OK] Patched {target}")


if __name__ == "__main__":
    patch_manifest()
    patch_gradle()
