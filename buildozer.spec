[app]
title = LanTransfert
package.name = lantransfert
package.domain = org.lantransfert
source.dir = .
source.include_exts = py,png,jpg,kv,atlas
version = 1.0

# androidstorage4kivy : sélecteur de fichiers + enregistrement dans la galerie/Téléchargements
requirements = python3,kivy==2.3.0,pillow,pyjnius,android,androidstorage4kivy

orientation = portrait
fullscreen = 0

android.permissions = android.permission.INTERNET, android.permission.ACCESS_NETWORK_STATE, android.permission.ACCESS_WIFI_STATE, android.permission.CHANGE_WIFI_MULTICAST_STATE, android.permission.WAKE_LOCK, (name=android.permission.WRITE_EXTERNAL_STORAGE;maxSdkVersion=28)
android.api = 34
android.minapi = 24
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True
android.enable_androidx = True
android.gradle_dependencies = androidx.documentfile:documentfile:1.0.1

[buildozer]
log_level = 2
warn_on_root = 1
