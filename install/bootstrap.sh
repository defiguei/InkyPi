#!/usr/bin/env bash
# =============================================================================
# InkyPi — installation en une commande (fork defiguei/InkyPi)
#
# Sur un Raspberry Pi fraîchement installé (Raspberry Pi OS Lite, Wi-Fi et SSH
# configurés avec Raspberry Pi Imager), connecté en SSH :
#
#   curl -fsSL https://raw.githubusercontent.com/defiguei/InkyPi/main/install/bootstrap.sh | bash
#
# Le script pose quelques questions (écran, nom, fuseau horaire, accès à
# distance), puis installe tout : application, driver de l'écran, mise à jour
# automatique et Tailscale. Au redémarrage, l'écran affiche des QR codes pour
# ouvrir l'app et relier le cadre à Tailscale.
#
# Variables utiles :
#   INKYPI_REPO, INKYPI_BRANCH, INKYPI_DIR   source et dossier d'installation
#   INKYPI_DRY_RUN=1                         affiche les commandes sans rien modifier
# =============================================================================

# Everything lives in main(), called on the last line: with `curl | bash`,
# bash must have read the whole script before a command can consume stdin.

REPO_URL=${INKYPI_REPO:-https://github.com/defiguei/InkyPi.git}
BRANCH=${INKYPI_BRANCH:-main}
DEST=${INKYPI_DIR:-$HOME/InkyPi}
DRY_RUN=${INKYPI_DRY_RUN:-0}
TITLE="Installation InkyPi"

bold=$'\e[1m'; green=$'\e[32m'; red=$'\e[31m'; yellow=$'\e[33m'; normal=$'\e[0m'

step()  { echo; echo "${bold}==> $*${normal}"; }
ok()    { echo "    ${green}✔${normal} $*"; }
warn()  { echo "    ${yellow}!${normal} $*"; }
fail()  { echo; echo "${red}${bold}✘ $*${normal}" >&2; exit 1; }

run() {
  if [ "$DRY_RUN" = 1 ]; then
    echo "    [simulation] $*"
  else
    "$@"
  fi
}

have_tty() { [ -r /dev/tty ] && [ -w /dev/tty ]; }
use_whiptail() { command -v whiptail >/dev/null 2>&1 && have_tty && [ -n "${TERM:-}" ] && [ "$TERM" != dumb ]; }

# ask_menu "question" default tag1 label1 tag2 label2 ...  -> echoes the tag
ask_menu() {
  local question=$1 default=$2; shift 2
  if use_whiptail; then
    whiptail --title "$TITLE" --default-item "$default" --menu "$question" 22 76 10 "$@" \
      3>&1 1>/dev/tty 2>&3 </dev/tty || fail "Installation annulée."
  else
    local i=1 tags=() answer
    { echo; echo "$question"; } >/dev/tty
    while [ $# -gt 0 ]; do
      echo "  $i) $2" >/dev/tty; tags+=("$1"); shift 2; i=$((i + 1))
    done
    read -r -p "Choix [$default] : " answer </dev/tty
    if [ -z "$answer" ]; then echo "$default"
    elif [[ $answer =~ ^[0-9]+$ ]] && [ "$answer" -ge 1 ] && [ "$answer" -le ${#tags[@]} ]; then
      echo "${tags[$((answer - 1))]}"
    else echo "$answer"; fi
  fi
}

ask_text() {
  local question=$1 default=$2 answer
  if use_whiptail; then
    whiptail --title "$TITLE" --inputbox "$question" 12 76 "$default" 3>&1 1>/dev/tty 2>&3 </dev/tty \
      || fail "Installation annulée."
  else
    read -r -p "$question [$default] : " answer </dev/tty
    echo "${answer:-$default}"
  fi
}

ask_yes() {
  local question=$1 answer
  if use_whiptail; then
    whiptail --title "$TITLE" --yesno "$question" 14 76 </dev/tty >/dev/tty 2>&1
  else
    read -r -p "$question [O/n] : " answer </dev/tty
    [[ ! $answer =~ ^[nN] ]]
  fi
}

check_system() {
  step "Vérification du Raspberry Pi"
  [ "$(id -u)" != 0 ] || fail "Lance ce script avec ton utilisateur normal (pas sudo) : il demandera le mot de passe quand il le faudra."
  have_tty || fail "Ce script pose des questions : lance-le depuis un terminal (SSH)."

  local model arch mem_mb codename
  model=$(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo "inconnu")
  arch=$(uname -m)
  mem_mb=$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo)
  codename=$(. /etc/os-release 2>/dev/null; echo "${VERSION_CODENAME:-?}")
  ok "$model · $arch · ${mem_mb} Mo de RAM · Debian $codename"

  case "$arch" in
    aarch64|armv7l) ;;
    armv6l) fail "Ce Pi (Pi Zero W 1re génération ou Pi 1) est trop ancien : Chromium, utilisé par les plugins Météo, Calendrier, Horloge…, n'existe pas pour lui. Il faut au minimum un Pi Zero 2 W." ;;
    *) fail "Processeur $arch non pris en charge : ce script est fait pour un Raspberry Pi." ;;
  esac
  [ "$mem_mb" -ge 400 ] || warn "Moins de 400 Mo de RAM : l'installation sera lente."
  case "$codename" in
    bookworm|trixie) ;;
    *) warn "Raspberry Pi OS $codename non testé (testé : bookworm, trixie)." ;;
  esac
  curl -fsS --max-time 15 -o /dev/null https://github.com || fail "Pas d'accès à Internet (github.com injoignable). Vérifie le Wi-Fi."
  ok "Connexion Internet"
}

ask_questions() {
  step "Quelques questions"
  SCREEN=$(ask_menu "Quel écran ?

Astuce : la référence est imprimée au dos de l'écran ou sur la nappe.
« 7.3inch e-Paper (E) » et « (F) » se ressemblent mais n'utilisent PAS le
même driver : un mauvais choix donne des couleurs fausses (la mire de test,
dans l'app, permet de vérifier)." epd7in3e \
    epd7in3e  "Waveshare 7.3\" (E) — Spectra 6, 6 couleurs" \
    epd7in3f  "Waveshare 7.3\" (F) — ACeP, 7 couleurs dont orange" \
    epd4in0e  "Waveshare 4\" (E) — Spectra 6" \
    epd5in65f "Waveshare 5.65\" (F) — ACeP 7 couleurs" \
    inky      "Pimoroni Inky Impression (détecté automatiquement)" \
    autre     "Autre modèle Waveshare (saisir son nom)") || exit 1
  if [ "$SCREEN" = autre ]; then
    SCREEN=$(ask_text "Nom du driver Waveshare (ex. epd13in3e), tel que dans github.com/waveshareteam/e-Paper :" "") || exit 1
    [[ $SCREEN =~ ^[A-Za-z0-9_./-]+$ ]] || fail "Nom de driver invalide."
  fi

  NAME=$(ask_text "Nom du cadre (affiché sur l'écran et dans l'app) :" "InkyPi") || exit 1
  NAME=${NAME//\"/}

  ORIENTATION=$(ask_menu "Orientation du cadre ?" horizontal \
    horizontal "Paysage (horizontal)" \
    vertical   "Portrait (vertical)") || exit 1

  local tz
  tz=$(timedatectl show -p Timezone --value 2>/dev/null || echo UTC)
  case "$tz" in UTC|Etc/*|"") tz="Europe/Zurich" ;; esac
  TIMEZONE=$(ask_text "Fuseau horaire (ex. Europe/Zurich, Europe/Paris, America/Montreal) :" "$tz") || exit 1
  [ -e "/usr/share/zoneinfo/$TIMEZONE" ] || fail "Fuseau horaire inconnu : $TIMEZONE"

  if ask_yes "Accès à distance avec Tailscale (gratuit) ?

Il permet d'ouvrir le cadre depuis n'importe où, en HTTPS : c'est ce qui
permet d'installer l'app sur le téléphone. Au redémarrage, l'écran affichera
un QR code pour relier le cadre à ton compte Tailscale."; then
    REMOTE=tailscale
  else
    REMOTE=off
  fi

  local summary="Écran : $SCREEN
Nom : $NAME
Orientation : $ORIENTATION
Fuseau horaire : $TIMEZONE
Accès à distance : $([ "$REMOTE" = tailscale ] && echo "Tailscale" || echo "non")
Dossier : $DEST

L'installation prend 15 à 60 minutes selon le Pi, puis il redémarre."
  ask_yes "$summary

Lancer l'installation ?" || fail "Installation annulée."
}

get_sources() {
  step "Téléchargement d'InkyPi"
  run sudo apt-get update -qq
  run sudo apt-get install -y -qq git >/dev/null
  if [ -d "$DEST/.git" ]; then
    run git -C "$DEST" fetch -q origin "$BRANCH"
    run git -C "$DEST" checkout -q "$BRANCH"
    run git -C "$DEST" merge -q --ff-only "origin/$BRANCH" || fail "$DEST contient des modifications locales : mets-les de côté puis relance."
    ok "Dépôt mis à jour dans $DEST"
  elif [ -e "$DEST" ]; then
    fail "$DEST existe déjà et n'est pas un dépôt InkyPi."
  else
    run git clone -q --branch "$BRANCH" "$REPO_URL" "$DEST"
    ok "Dépôt cloné dans $DEST"
  fi
}

install_app() {
  step "Installation de l'application (c'est la partie longue)"
  local args=()
  [ "$SCREEN" = inky ] || args=(-W "$SCREEN")
  # stdin from /dev/null: install.sh ends by asking about a reboot, done below
  run sudo bash "$DEST/install/install.sh" "${args[@]}" </dev/null || fail "install.sh a échoué (voir les messages ci-dessus)."
  ok "Application installée"
}

configure() {
  step "Configuration"
  run sudo timedatectl set-timezone "$TIMEZONE"
  ok "Fuseau horaire : $TIMEZONE"

  local config="$DEST/src/config/device.json"
  run sudo env NAME="$NAME" TIMEZONE="$TIMEZONE" ORIENTATION="$ORIENTATION" REMOTE="$REMOTE" \
    python3 - "$config" <<'PY'
import json, os, sys
path = sys.argv[1]
with open(path) as f:
    config = json.load(f)
config.update({
    "name": os.environ["NAME"],
    "timezone": os.environ["TIMEZONE"],
    "orientation": os.environ["ORIENTATION"],
    "remote_access": os.environ["REMOTE"],
    "startup": True,                 # show the welcome screen (QR codes) at next boot
})
with open(path, "w") as f:
    json.dump(config, f, indent=4)
PY
  ok "Nom, orientation et écran d'accueil enregistrés"

  run sudo bash "$DEST/install/autoupdate/install.sh" --branch "$BRANCH" >/dev/null
  ok "Mise à jour automatique (toutes les 15 min depuis GitHub)"
}

install_tailscale() {
  [ "$REMOTE" = tailscale ] || return 0
  step "Tailscale"
  if command -v tailscale >/dev/null 2>&1; then
    ok "Déjà installé"
  else
    # official installer, adds Tailscale's apt repository
    if [ "$DRY_RUN" = 1 ]; then
      echo "    [simulation] curl -fsSL https://tailscale.com/install.sh | sh"
    else
      curl -fsSL https://tailscale.com/install.sh | sh || fail "Installation de Tailscale impossible."
    fi
    ok "Installé"
  fi
  run sudo systemctl enable --now tailscaled >/dev/null 2>&1 || true
  run sudo tailscale set --operator="$USER" >/dev/null 2>&1 || true
  ok "Connexion au compte : par QR code sur l'écran, au redémarrage"
}

finish() {
  local host ip
  host=$(hostname)
  ip=$(hostname -I 2>/dev/null | awk '{print $1}')
  step "${green}C'est installé !${normal}"
  cat <<EOF

    Au redémarrage, l'écran affiche (en 1 à 2 minutes) :
      • un QR code pour ouvrir l'app depuis ton téléphone (même Wi-Fi) ;
$([ "$REMOTE" = tailscale ] && echo "      • un QR code pour relier le cadre à Tailscale, puis son adresse HTTPS.")

    Adresse de l'app : http://$host.local/app/   (ou http://$ip/app/)
    Mises à jour     : automatiques, toutes les 15 minutes.

EOF
  if [ "$DRY_RUN" = 1 ]; then
    echo "    [simulation] sudo reboot"
    return
  fi
  echo "Redémarrage dans 10 secondes (Ctrl+C pour annuler)…"
  sleep 10
  sudo reboot
}

main() {
  echo "${bold}InkyPi — installation${normal}"
  [ "$DRY_RUN" = 1 ] && warn "Mode simulation : rien ne sera modifié."
  check_system
  if [ "$DRY_RUN" != 1 ]; then
    sudo -v </dev/tty || fail "Mot de passe sudo requis."
    # keep sudo alive during the long install
    while true; do sudo -n true; sleep 50; kill -0 "$$" 2>/dev/null || exit; done 2>/dev/null &
  fi
  ask_questions
  get_sources
  install_app
  configure
  install_tailscale
  finish
}

main "$@"
