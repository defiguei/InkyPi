# InkyPi — cadre photo e-ink

Un cadre à encre électronique piloté par un Raspberry Pi : tes photos, la météo,
ton calendrier, une horloge… sans écran lumineux ni notifications. On l'utilise
depuis une **app installable sur le téléphone**, à la maison comme à distance.

Ce dépôt est un fork de [fatihak/InkyPi](https://github.com/fatihak/InkyPi)
(l'ancien README est dans [docs/README-upstream.md](docs/README-upstream.md)). Il ajoute :

- **Installation en une commande**, avec questions guidées et QR codes sur l'écran ;
- **App mobile** (onglets Cadre, Photos, Playlists, Réglages) : envoyer une photo,
  la garder affichée, rejouer une photo, lancer un élément de playlist ;
- **Couleurs fidèles** : les images sont calculées avec les vraies teintes de
  l'écran, réglage du contraste, de la saturation, etc. avec un aperçu du rendu ;
- **Affichage deux fois plus rapide** (plus de « nettoyage » avant chaque image) ;
- **Accès à distance en HTTPS** avec Tailscale, configuré par QR code ;
- **Mises à jour automatiques** depuis GitHub, avec retour en arrière si ça casse ;
- Espace libre sur la carte SD et mire de test des couleurs dans l'app.

<img src="docs/images/ecran_accueil.png" alt="Écran d'accueil du cadre avec ses QR codes" width="560">

## Matériel

| | Recommandé | Remarques |
|---|---|---|
| Raspberry Pi | **Pi Zero 2 W** minimum, Pi 3, 4 ou 5 | Le Pi Zero W de 1re génération n'est **pas** pris en charge (pas de Chromium) |
| Carte microSD | 16 Go ou plus | |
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

Ensuite tout est automatique (15 à 60 minutes selon le Pi), puis il redémarre.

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
| **Cadre** | Voir l'image affichée, envoyer une photo (cadrage, bords, « garder affichée 1 h / jusqu'à demain / toujours ») |
| **Photos** | Les 20 dernières photos envoyées : réafficher ou supprimer |
| **Playlists** | Afficher tout de suite un élément (météo, calendrier…), passer au suivant |
| **Réglages** | Rendu de l'image avec aperçu, nettoyage de l'écran, accès au cadre, mire de test, carte SD |

Les plugins (météo, calendrier, horloge, journaux…) et les playlists se
configurent dans l'**interface complète** (lien en haut de l'app).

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
| `inkypi.local` ne répond pas | Utilise l'adresse IP affichée sur l'écran d'accueil (certains Android ne gèrent pas les noms `.local`). |
| Le QR code Tailscale a expiré | Réglages → **Écran d'accueil sur le cadre**, ou bouton **Connecter Tailscale**. |
| Autre chose | Journaux : `journalctl -u inkypi -n 100` et `journalctl -u inkypi-autoupdate -n 50` |

Voir aussi le [guide de dépannage d'origine](docs/troubleshooting.md) (en anglais).

## Développement

```bash
python -m venv venv && venv/bin/pip install -r install/requirements.txt -r install/requirements-dev.txt
python src/inkypi.py --dev          # http://localhost:8080/app/ (écran simulé)
PYTHONPATH=src pytest               # tests
```

- Code propre au fork : `src/blueprints/pwa*.py`, `src/templates/pwa.html`,
  `src/static/pwa/`, `src/display/eink_palette.py`, `src/utils/{remote_access,setup_screen,welcome}.py`,
  `install/bootstrap.sh`, `install/autoupdate/`.
- Déployer = pousser sur `main` : le cadre se met à jour tout seul en 15 minutes au plus.

## Licence

GPL 3.0, comme le projet d'origine : voir [LICENSE](LICENSE). Polices et icônes :
voir [docs/attribution.md](docs/attribution.md).
