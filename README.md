# Caviar

Le marqueur noir des PDF : une appli Windows qui repère les données personnelles dans un PDF et les supprime pour de bon, sans connexion Internet.

![Caviar](images/caviar.png)

- **Détection automatique** : noms, dates de naissance, adresses, téléphones, e-mails, numéros de sécurité sociale
- **Suppression réelle** : le texte est retiré du fichier, pas seulement recouvert, puis le résultat est contrôlé
- **Étiquettes** : « [NOM] » ou l'âge à la place d'une bande noire
- **Traitement par lot** : tout un dossier à la suite
- **L'original n'est jamais modifié**

![Avant et après](images/caviar-avant-apres.png)

> La détection peut oublier ou se tromper : relisez toujours le résultat. Les documents des captures sont fictifs.

## Lancer

Python 3.12 sous Windows :

```powershell
pip install -r requirements.txt
python caviar.py
```

Pour fabriquer le programme : `python build.py`.

## Licence

[AGPL-3.0](LICENSE), comme `PyMuPDF` sur lequel l'appli repose.

---

Construit par Thierry « T-tøø » en dialoguant avec [Claude Code](https://claude.com/claude-code). D'autres projets sur [mon portfolio](https://titou06fr.github.io/portfolio/).
