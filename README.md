# iOS MCP Bridge для Termux и Codex

Проверенная среда — Android 15 без root, Termux, Ubuntu 24.04 ARM64 в PRoot, iPhone 13 mini на iOS 26.5.2. Связь идёт по Lightning через USB-OTG. Android выдаёт файловый дескриптор через Termux:API, Termux `usbmuxd` читает его через пропатченный `libusb`, а Ubuntu подключается к Unix-сокету. Для Instruments Python поднимает CoreDevice/RemoteXPC в userspace. Доступ к TUN запрещён ядром Android.

## Запуск и восстановление

```bash
cd /root/ios-codex-bridge
./bridge usb-list
./bridge start
./bridge wda-start
./bridge status
```

На iPhone выберите **Trust** и подтвердите кодом на самом телефоне, если появится запрос. При первичном сопряжении выполните `./bridge pmd lockdown pair`. Если переключатель Developer Mode скрыт, выполните `./bridge pmd amfi reveal-developer-mode`. На iPhone откройте **Settings → Privacy & Security → Developer Mode**, включите режим, выполните предложенную перезагрузку, разблокируйте телефон и подтвердите **Turn On**.

После отключения кабеля или перезапуска iPhone выполните `./bridge reconnect`. Termux:API может повторно запросить разрешение на USB. При нескольких USB-устройствах укажите путь из `./bridge usb-list`, например `./bridge reconnect /dev/bus/usb/001/002`. Команда `./bridge stop` останавливает управляемый XCTest runner и этот экземпляр usbmuxd. Сопряжение и идентификатор runner сохраняются. `./bridge reconnect` перезапускает и USB, и WDA. Команда `./bridge pmd …` передаёт аргументы в pymobiledevice3 с адресом нужного сокета.

Для получения PNG отдельной командой:

```bash
./bridge pmd developer dvt screenshot --userspace captures/iphone.png
```

## Codex

Глобальная регистрация `ios_bridge` уже существует. Проверьте её через `codex mcp get ios_bridge`. В уже открытом TUI выполните `/mcp`, чтобы проверить доступность. Если он показывает старый список, откройте новый сеанс Codex.

- `status`, `list_apps`, `screenshot`, `launch_app` и `accessibility_items` проверены на iPhone. `accessibility_items` возвращает элементы в порядке перехода фокуса.
- `start_preview` выдаёт локальный URL для браузера на планшете. При запущенном WDA по USB проверено 10 кадров/с. При остановленном WDA укажите `source="instruments"` или используйте автоматический выбор. В тесте Instruments выдавал около 1,4–1,7 кадра/с. `stop_preview` закрывает URL и активные подключения. Поток работает, пока жив экземпляр MCP.
- `wda_status`, `ui_tree`, `window_size`, `tap`, `swipe`, `scroll`, `tap_element`, `type_text` используют WebDriverAgent и проверены на iPhone. Для координат берите точки из `window_size` или из дерева WDA. PNG содержит физические пиксели и может быть в три раза крупнее по каждой оси.
- При перезапуске WDA сервер очищает устаревшую сессию после ошибки и следующее обращение создаёт новую. Для сброса заранее используйте `reset_wda_session`.
- WDA слушает порты 8100 и 9100 на loopback iPhone. MCP обращается к ним через USB. Локальная трансляция на планшете требует URL с токеном.

## Установка на этом планшете

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
python3 setup-native.py
codex mcp add ios_bridge -- /root/ios-codex-bridge/bridge mcp
```

`setup-native.py` использует индекс APT нативного Termux и сверяет SHA-256 пакетов. Пакеты извлекаются в закрытую папку `/data/data/com.termux/files/home/.local/share/ios-codex-bridge`. Две ссылки в `$PREFIX/libexec` дают штатным скриптам Termux:API найти API-клиент и callback. Скрипт сохраняет существующие файлы по этим путям. Сопряжение хранится в закрытых каталогах Termux и pymobiledevice3. iLoader также использует ссылку `/run/usbmuxd` на частный сокет проекта.

## WebDriverAgent

Скачан официальный `WebDriverAgentRunner-Runner.zip` версии 17.2.0 для физического iPhone. `prepare-wda.py` упаковывает его в IPA. Режим `--iloader` использует идентификатор вложенного XCTest-пакета с префиксом идентификатора runner. Это нужно, поскольку iLoader проверяет префиксы пакетов внутри `PlugIns`. Подпись выполняется в iLoader под Apple Account. Для бесплатного Personal Team срок действия профиля обычно семь дней. Учётные данные вводятся в окне iLoader на планшете.

Подпись и установка проверены в iLoader 2.4.3 на планшете. Для обновления подписи запустите `./bridge signing-ui`, переключитесь в Termux:X11, войдите в iLoader, выберите iPhone и через **Import IPA** откройте файл:

```text
/root/ios-codex-bridge/downloads/WebDriverAgent-17.2.0-iloader.ipa
```

После установки проверьте доверие в **Settings → General → VPN & Device Management**, если iOS снова его запросит. Затем выполните `./bridge wda-start`. Если iLoader изменит идентификатор приложения, найдите строку WebDriverAgent в `./bridge pmd apps list --type User` и передайте точный идентификатор в `./bridge wda-start <bundle-id>`. Для просмотра журнала работы runner откройте `/data/data/com.termux/files/usr/var/run/ios-bridge/wda.log`.

Если iLoader открывает белое окно в Termux:X11, запустите его с `GDK_BACKEND=x11 WEBKIT_DISABLE_COMPOSITING_MODE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1 LIBGL_ALWAYS_SOFTWARE=1`. AppImage распакован через `--appimage-extract`, поскольку Android не даёт PRoot использовать `/dev/fuse`.

Для установки образа разработчика используйте `./bridge pmd mounter auto-mount`. На этом iPhone сработал автоматический выбор транспорта. Явное принудительное `--userspace` для команды монтирования привело к обрыву RSD. Скриншоты через Instruments работают после включения Developer Mode и до монтирования DDI.

## Исследованные варианты

- [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) и его [userspace-туннель](https://doronz88.github.io/pymobiledevice3/guides/ios17-tunnels/) работают в текущем PRoot.
- [libimobiledevice](https://github.com/libimobiledevice/libimobiledevice) использует этот же USB-слой. Подход с передачей дескриптора описан в [Termux usbmuxd](https://github.com/usedoperative-sudo/termux-usbmuxd). В Ubuntu проброс необработанного USB напрямую закрыт Android SELinux.
- [go-ios](https://github.com/danielpaulus/go-ios) публикует ARM64 в общем Linux-архиве. Бинарник 1.3.2 запускается в PRoot и поддерживает userspace-туннель. Бинарник увидел iPhone через USB. Его локальная подпись требует P12 и профиля.
- [Appium и предсобранный WDA](https://appium.github.io/appium-xcuitest-driver/latest/guides/run-prebuilt-wda/) позволяют взять готовый XCTest runner. Полноценный Appium-сервер для этого MCP не требуется, потому что клиент обращается к WDA напрямую.
- [iLoader](https://github.com/nab138/iloader) даёт путь подписи на Linux ARM64. [SideStore](https://docs.sidestore.io/docs/installation/install.html) умеет обновлять подпись на iPhone, но сохранение вложенного `.xctest` зависит от реализации подписчика.
- На iOS 26.5.2 CoreDevice HID перечисляет виртуальные устройства ввода. Команда нажатия pymobiledevice3 требует штатной медиасессии, а этот путь трансляции требует iOS 27. Для текущего iPhone нажатия и видеопоток идут через WDA. [pymobiledevice3 CoreDevice](https://github.com/doronz88/pymobiledevice3/blob/master/docs/guides/cli-recipes.md)
- Для Wi-Fi сначала требуется включить сетевые соединения для сопряжённого хоста. В данной конфигурации используется USB. [UxPlay](https://github.com/FDH2/UxPlay) остаётся вариантом AirPlay с ручным запуском на iPhone.
