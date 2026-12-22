r"""Fabrique Caviar.exe et le paquet à donner aux collègues.

Usage : python build.py
Résultat : dist\Caviar\ (programme) et dist\Caviar-installation.zip
(à décompresser puis double-cliquer sur « Installer Caviar.bat »).

Aucun Python n'est nécessaire sur le poste des collègues. WebView2 (Edge)
est déjà présent sur Windows 10/11 à jour.
"""
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist")
APP = os.path.join(DIST, "Caviar")

# modules lourds inutiles ici (tirés par d'autres paquets installés sur le poste de développement)
EXCLUDE = ["numpy", "onnxruntime", "pandas", "matplotlib", "scipy", "tkinter", "PIL", "pytest",
           "IPython", "jupyter", "notebook", "pymupdf4llm", "pymupdf.layout", "cv2", "torch"]

INSTALLER = r"""@echo off
chcp 65001 >nul
rem Installe Caviar pour l'utilisateur courant (aucun droit administrateur nécessaire)
set "DEST=%LOCALAPPDATA%\Programs\Caviar"
echo Installation de Caviar dans %DEST% ...
taskkill /im Caviar.exe /f >nul 2>&1
if exist "%DEST%" rmdir /s /q "%DEST%"
xcopy "%~dp0Caviar" "%DEST%\" /e /i /q /y >nul || goto :erreur
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = New-Object -ComObject WScript.Shell;" ^
  "foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {" ^
  "  $l = $s.CreateShortcut((Join-Path $dir 'Caviar.lnk'));" ^
  "  $l.TargetPath = '%DEST%\Caviar.exe'; $l.WorkingDirectory = '%DEST%';" ^
  "  $l.IconLocation = '%DEST%\Caviar.exe,0'; $l.Description = 'Caviarder des PDF'; $l.Save() }" || goto :erreur
echo.
echo Caviar est installé : raccourci sur le Bureau et dans le menu Démarrer.
pause
exit /b 0
:erreur
echo.
echo L'installation a échoué.
pause
exit /b 1
"""

UNINSTALLER = r"""@echo off
chcp 65001 >nul
taskkill /im Caviar.exe /f >nul 2>&1
powershell -NoProfile -Command ^
  "Remove-Item -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Caviar.lnk'), (Join-Path ([Environment]::GetFolderPath('Programs')) 'Caviar.lnk')"
echo Caviar va être désinstallé (vos préférences restent dans %APPDATA%\Caviar).
pause
cd /d "%TEMP%"
rem ce fichier est dans le dossier supprimé : (goto) le referme avant la suppression
(goto) 2>nul & rmdir /s /q "%LOCALAPPDATA%\Programs\Caviar"
"""

README = """Caviar - caviardage de PDF
==========================

Installation : double-cliquez sur « Installer Caviar.bat ».
Un raccourci « Caviar » apparaît sur le Bureau et dans le menu Démarrer.

Tout se passe sur votre ordinateur : aucun document n'est envoyé sur Internet.
L'original n'est jamais modifié, une copie caviardée est créée à côté.

Si Windows affiche « Windows a protégé votre ordinateur » au premier lancement :
cliquez sur « Informations complémentaires » puis « Exécuter quand même ».

Désinstallation : « Désinstaller Caviar.bat » dans le dossier
%LOCALAPPDATA%\\Programs\\Caviar.
"""


def main():
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
           "--name", "Caviar", "--icon", os.path.join(HERE, "caviar-v2.ico"),
           "--distpath", DIST, "--workpath", os.path.join(HERE, "build"), "--specpath", os.path.join(HERE, "build")]
    for f in ("ui.html", "caviar.png", "caviar.ico"):
        cmd += ["--add-data", f"{os.path.join(HERE, f)};."]
    for m in EXCLUDE:
        cmd += ["--exclude-module", m]
    subprocess.run(cmd + [os.path.join(HERE, "caviar.py")], check=True)

    def write(path, text):
        # les .bat sont lus par cmd : fins de ligne Windows, UTF-8 sans BOM (chcp 65001)
        with open(path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(text)

    write(os.path.join(APP, "Désinstaller Caviar.bat"), UNINSTALLER)
    pack = os.path.join(DIST, "paquet")
    shutil.rmtree(pack, ignore_errors=True)
    shutil.copytree(APP, os.path.join(pack, "Caviar"))
    write(os.path.join(pack, "Installer Caviar.bat"), INSTALLER)
    write(os.path.join(pack, "LISEZ-MOI.txt"), README)
    archive = os.path.join(DIST, "Caviar-installation.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(pack):
            for f in files:
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, pack))
    shutil.rmtree(pack)
    size = os.path.getsize(archive) / 1e6
    print(f"\nOK : {archive} ({size:.0f} Mo)")


if __name__ == "__main__":
    main()
