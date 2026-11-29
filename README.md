# InkyPi — cadre photo e-ink

Un cadre à encre électronique piloté par un Raspberry Pi : tes photos, la météo,
ton agenda, une horloge… sans écran lumineux ni notifications. On l'utilise
depuis une **app installable sur le téléphone**, à la maison comme à distance.

- **Photothèque** : import de dizaines de photos d'un coup, rangement en
  dossiers, tri par date de prise, lieu (calculé hors ligne) ou nom,
  sélection multiple ;
- **Playlists** simples : des photos, des dossiers et des widgets, avec une
  fréquence, des jours et des heures, et des dates de début et de fin ;
- **Widgets** dessinés pour l'e-ink : Tableau du jour, Météo, Calendrier,
  Horloge, Souvenirs (« il y a 3 ans · Lausanne ») ;
- **Couleurs fidèles** : les images sont calculées avec les vraies teintes de
  l'écran, avec un aperçu du rendu ;
- **Réglages depuis l'app** : Wi-Fi, sens du cadre, fuseau horaire, accès à
  distance en HTTPS (Tailscale), place sur la carte SD ;
- **Installation en une commande** et **mises à jour automatiques** depuis
  GitHub, avec retour en arrière si ça casse.

<img src="docs/images/ecran_accueil.png" alt="Écran d'accueil du cadre avec ses QR codes" width="560">

Ce projet est né d'un fork de [fatihak/InkyPi](https://github.com/fatihak/InkyPi) ;
il n'en garde que les pilotes d'écran.

## Matériel

| | Recommandé | Remarques |
|---|---|---|
| Raspberry Pi | **Pi Zero 2 W** minimum, Pi 3, 4 ou 5 | Le Pi Zero W de 1re génération n'est **pas** pris en charge |
| Carte microSD | 16 Go ou plus | ≈ 300 Ko par photo : 16 Go suffisent pour des dizaines de milliers de photos |
| Écran | Waveshare 7.3" (E) Spectra 6, ou un autre écran [Waveshare](https://www.waveshare.com/product/raspberry-pi/displays/e-paper.htm) / [Pimoroni Inky](https://shop.pimoroni.com/) | Avec un connecteur GPIO 40 broches soudé |
| Alimentation | Officielle Raspberry Pi | |

## Installation

### 1. Préparer la carte SD (5 minutes)

Avec [Raspberry Pi Imager](https://www.raspberrypi.com/software/) :

1. **Appareil** : ton modèle de Pi. **Système** : *Raspberry Pi OS Lite (64-bit)*.
2. Quand Imager propose de **personnaliser** les réglages :
   - nom d'hôte : `inkypi` ;
   - nom d'utilisateur et mot de passe (à retenir) ;
   - **Wi-Fi** : nom et mot de passe de ton réseau ;
   - fuseau horaire et clavier ;
   - **Services** : activer **SSH** (avec mot de passe).
3. Écris la carte, mets-la dans le Pi, branche l'écran puis l'alimentation.

### 2. Lancer l'installation (une commande)

Depuis un ordinateur sur le même Wi-Fi, ouvre un terminal (PowerShell sur Windows) :

```bash
ssh ton-utilisateur@inkypi.local
```

Puis colle cette commande :

```bash
curl -fsSL https://raw.githubusercontent.com/defiguei/InkyPi/main/install/bootstrap.sh | bash
```

Le script demande :

- **le modèle d'écran.** Regarde l'étiquette au dos : *7.3inch e-Paper **(E)*** et *(F)*
  se ressemblent mais n'ont pas le même driver ;
- le nom du cadre, son orientation et le fuseau horaire ;
- si tu veux l'**accès à distance** (Tailscale, gratuit).

Ensuite tout est automatique (10 à 40 minutes selon le Pi), puis il redémarre.

### 3. Scanner les QR codes

Une à deux minutes après le redémarrage, l'écran affiche :

1. **À la maison** : un QR code qui ouvre l'app sur ton téléphone (même Wi-Fi) ;
2. **Accès à distance** : un QR code pour relier le cadre à ton compte
   [Tailscale](https://tailscale.com). Une fois connecté, l'écran se redessine avec
   l'adresse **HTTPS** du cadre (`https://inkypi.<ton-réseau>.ts.net/app/`).

Pour **installer l'app** sur le téléphone, installe aussi l'app Tailscale sur le
téléphone (même compte), ouvre l'adresse HTTPS, puis :

- iPhone : Partager → **Sur l'écran d'accueil** ;
- Android : menu ⋮ → **Installer l'application**.

> La toute première fois, Tailscale peut demander d'**activer le HTTPS** sur ton
> réseau : l'écran (et l'onglet Réglages) affiche alors le lien pour le faire.

L'écran d'accueil peut être réaffiché à tout moment : onglet **Réglages →
Écran d'accueil sur le cadre**.

## Utilisation

| Onglet | Ce qu'on y fait |
|---|---|
| **Cadre** | Voir l'image affichée et la playlist en cours, passer à l'image suivante, envoyer une photo tout de suite (cadrage, bords, « garder 1 h / jusqu'à demain / toujours ») |
| **Photos** | Importer plusieurs photos d'un coup, les ranger en dossiers, trier par date, lieu ou nom, chercher. **Sélectionner** (ou appui long) pour déplacer, supprimer ou faire une playlist |
| **Playlists** | Créer une playlist à partir de dossiers, de photos choisies et de widgets ; régler la fréquence, les jours et heures, les dates ; la lancer à la main |
| **Widgets** | Choisir le lieu de la météo et les calendriers (liens iCal), régler chaque widget, voir l'aperçu, l'afficher |
| **Réglages** | Nom, sens et fuseau du cadre, Wi-Fi, rendu de l'image, accès à distance, carte SD, redémarrer |

Quand plusieurs playlists sont actives en même temps, celle qui a des dates
gagne, puis celle qui a des horaires, puis la plus récente. En dehors de toute
playlist, l'image reste affichée.

**Emmener le cadre ailleurs** : Réglages → Wi-Fi → « Ajouter un réseau » →
« Enregistrer pour plus tard » avant de partir. Le cadre s'y connectera tout seul.

**Calendrier Google** : sur ordinateur, Google Agenda → Paramètres → ton agenda →
« Adresse secrète au format iCal », à coller dans Widgets → Calendriers.

## Mises à jour

Le cadre vérifie GitHub toutes les 15 minutes et installe les nouveautés de la
branche `main`. Si la nouvelle version ne démarre pas, il revient à la précédente.
La version installée est indiquée en bas de l'onglet Cadre.

## Dépannage

| Problème | Solution |
|---|---|
| Couleurs fausses (vert affiché jaune, bleu affiché rouge…) | Réglages → **Mire de test**. Si une barre n'a pas la couleur écrite dessous, le driver ne correspond pas à l'écran (souvent *(E)* installé en *(F)* ou l'inverse) : relance l'installation et choisis le bon modèle. |
| Photos ternes ou sombres | Réglages → monte **Couleurs fidèles**, le **Contraste** ou la **Saturation**, regarde l'aperçu puis « Enregistrer et réafficher ». |
| Traces de l'image précédente | Réglages → active **Nettoyer l'écran avant chaque image** (affichage deux fois plus lent). |
| L'import de photos s'arrête | Garde l'app ouverte pendant l'import ; les photos en erreur peuvent être renvoyées (« Réessayer »), celles déjà reçues ne sont pas doublées. |
| Une photo n'a pas de lieu | Le téléphone n'a pas enregistré la position (ou l'a retirée au partage). Sur iPhone, choisis « Options → Inclure la position » si proposé. |
| `inkypi.local` ne répond pas | Utilise l'adresse IP affichée sur l'écran d'accueil (certains Android ne gèrent pas les noms `.local`). |
| Le QR code Tailscale a expiré | Réglages → **Écran d'accueil sur le cadre**, ou bouton **Connecter Tailscale**. |
| Autre chose | Journaux : `journalctl -u inkypi -n 100` et `journalctl -u inkypi-autoupdate -n 50` |

## Développement

```bash
python -m venv venv && venv/bin/pip install -r install/requirements.txt -r install/requirements-dev.txt
python src/inkypi.py --dev          # http://localhost:8080/app/ (écran simulé)
PYTHONPATH=src pytest               # tests
```

| Dossier | Contenu |
|---|---|
| `src/frame/` | Photothèque, lieux hors ligne, playlists, planificateur, Wi-Fi |
| `src/widgets/` | Widgets dessinés avec Pillow (couleurs pures de l'écran, sans Chromium) |
| `src/blueprints/` | API de l'app (`/api/v1/...`) |
| `src/static/pwa/`, `src/templates/pwa.html` | L'app (JavaScript sans compilation) |
| `src/display/` | Pilotes d'écran et rendu des couleurs |
| `src/data/` | Villes du monde (GeoNames) |
| `install/` | Installation, mises à jour automatiques |

Déployer = pousser sur `main` : le cadre se met à jour tout seul en 15 minutes au plus.

## Licence

GPL 3.0, comme le projet d'origine : voir [LICENSE](LICENSE). Police et données :
voir [docs/attribution.md](docs/attribution.md).
