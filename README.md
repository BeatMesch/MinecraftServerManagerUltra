<h1 align="center">Minecraft Server Manager ULTRA</h1>

<p align="center">
  <b>Darmowy menedżer serwera Minecraft w Pythonie.</b><br>
  Instalacja serwera jednym kreatorem, konsola, gracze, pluginy i mody z Modrinth,<br>
  backupy, automatyzacja i samo-naprawa — wszystko w jednej ciemnej aplikacji.
</p>

<p align="center">
  <a href="https://github.com/BeatMesch/MinecraftServerManagerUltra/releases/download/v1.0/app_ultra.py"><b>⬇️ Pobierz Minecraft Server Manager ULTRA (wersja 1.0)</b></a>
  ·
  <a href="https://github.com/BeatMesch/MinecraftServerManagerUltra/releases">Wszystkie wydania</a>
</p>

<p align="center">
  <img src="screenshots/screenshot-home.png" alt="Pulpit Minecraft Server Manager ULTRA" width="800">
</p>

---

## ✨ Co potrafi

**🧙 Kreator instalacji**
Przy pierwszym uruchomieniu kreator prowadzi krok po kroku: folder serwera, typ serwera, wersja Minecrafta i ustawienia. Obsługiwane typy: **Vanilla, Paper, Spigot / Bukkit, Purpur, Fabric, Quilt, Forge i NeoForge** — pliki pobierają się automatycznie z oficjalnych źródeł (Mojang, Fabric, Paper i inne), a Spigot buduje się lokalnie przez BuildTools. Jest też samouczek pokazywany raz po instalacji.

**🏠 Pulpit**
Status serwera, gracze online, czas działania, obciążenie RAM i CPU z wykresem, przyciski **Start / Stop / Restart**, adres dla znajomych do skopiowania, ostatnia aktywność i zaplanowane zadania.

**🖧 Flota i wiele serwerów**
Do **12 profili serwerów** w jednej aplikacji — przełączanie, klonowanie, import istniejącego serwera i widok floty ze statusami wszystkich serwerów naraz. Lokalne konta użytkowników z hasłem, limit graczy i opcjonalna synchronizacja serwerów między komputerami.

**🖥 Konsola Serwera**
Logi na żywo z filtrowaniem i wyszukiwaniem, wpisywanie komend z uzupełnianiem, szybkie komendy i automatyczna naprawa typowych błędów z konsoli.

**👥 Gracze**
Lista graczy online, whitelista, operatorzy, bany, czat serwerowy i szybkie akcje na graczach.

**⚡ Szybkie Akcje**
Gotowe akcje administracyjne jednym kliknięciem, zadania cykliczne (komunikaty, zapisy, restarty), powitanie graczy, tryb konserwacji i odliczanie do restartu.

**💾 Backupy**
Kopie zapasowe świata ręcznie i automatycznie, przywracanie, raporty, dodatkowa kopia w innym miejscu i pilnowanie wolnego miejsca na dysku.

**🧩 Pluginy i mody**
Lista zainstalowanych dodatków z włączaniem, wyłączaniem i usuwaniem oraz wbudowana wyszukiwarka **Modrinth** (opcjonalnie także CurseForge z własnym kluczem API) — dodatki dobierane do wersji serwera, pobierane razem z wymaganymi zależnościami. Samo-naprawa wykrywa niekompatybilne mody i wymienia je na zgodne wersje.

**🔄 Wersja serwera**
Zmiana wersji Minecrafta z kopią zapasową przed zmianą i automatycznym dopasowaniem modów/pluginów do nowej wersji.

**📝 Edytor server.properties**
Ustawienia serwera edytowane w formularzu, bez ręcznego grzebania w pliku.

**⚙ Ustawienia i Pliki**
RAM i flagi JVM, ścieżka Javy, automatyzacja (auto-restart, auto-zapis, auto-backup, restart o wybranej godzinie, zatrzymanie przy braku graczy), automatyczne otwieranie portu przez **UPnP** oraz tunel **Playit.gg**, gdy router nie ma UPnP — serwer dostępny dla znajomych bez przekierowania portów.

<p align="center">
  <img src="screenshots/screenshot-plugins.png" alt="Zakładka Pluginy" width="800">
</p>

<p align="center">
  <img src="screenshots/screenshot-backups.png" alt="Zakładka Backupy" width="800">
</p>

---

## 📥 Instalacja

Wymagania: **Windows**, **Python 3.10+** (z tkinterem — na Windows jest w standardowej instalacji z [python.org](https://www.python.org/downloads/)) oraz **Java** odpowiednia dla wybranej wersji Minecrafta.

1. Pobierz `app_ultra.py` ze [strony wydań](https://github.com/BeatMesch/MinecraftServerManagerUltra/releases).
2. Uruchom:

```bash
python app_ultra.py
```

Aplikacja używa tylko biblioteki standardowej Pythona — nie trzeba nic doinstalowywać. Jedyny opcjonalny dodatek to `miniupnpc` do automatycznego otwierania portów (UPnP); program potrafi zainstalować go sam, gdy będzie potrzebny.

Konfiguracja i konta zapisują się w folderze `%APPDATA%\MinecraftServerManagerUltra`, a pliki serwera domyślnie w folderze `MinecraftServer` w katalogu domowym użytkownika (folder wybierasz w kreatorze).

> Serwer Minecrafta uruchamiasz na własnym komputerze — znajomi łączą się po Twoim adresie IP i porcie 25565 (program pomaga otworzyć port przez UPnP albo tunel Playit.gg).

---

## 🛠️ Uruchomienie ze źródeł

```bash
git clone https://github.com/BeatMesch/MinecraftServerManagerUltra.git
cd MinecraftServerManagerUltra
python app_ultra.py
```

Cała aplikacja to jeden plik `app_ultra.py` (ok. 11 200 linii) — łatwo go przejrzeć, zmienić i udostępnić dalej.

---

## 🧱 Technologie

- [Python](https://www.python.org) + Tkinter — interfejs (tylko biblioteka standardowa)
- [Mojang Piston Meta](https://piston-meta.mojang.com) i [Fabric Meta](https://meta.fabricmc.net) — wersje i pliki serwera
- [Modrinth API](https://docs.modrinth.com) — pluginy i mody (opcjonalnie CurseForge)
- [Playit.gg](https://playit.gg) — tunel, gdy nie da się otworzyć portu
- UPnP (`miniupnpc`, opcjonalnie) — automatyczne otwieranie portu na routerze

---

## ⚖️ Zastrzeżenia

Minecraft Server Manager ULTRA nie jest produktem Mojanga ani Microsoftu i nie jest z nimi powiązany. Minecraft jest znakiem towarowym Mojang AB. Program pobiera pliki serwera z oficjalnych źródeł i pomaga je uruchamiać — korzystanie z serwera podlega zasadom EULA Minecrafta.

## 📄 Licencja

[MIT](LICENSE)
