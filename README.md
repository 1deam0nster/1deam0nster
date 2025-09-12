NanoPi M1 OV5640 DVP (CAM500A) MJPEG Streaming (Python)
======================================================

Минимальный Python MJPEG-сервер для камеры OV5640 (CAM500A, DVP) на NanoPi M1 (Allwinner H3). Захват ведется через V4L2 с вывеской в HTTP как `multipart/x-mixed-replace`.

- По умолчанию используется `ffmpeg` (v4l2 -> image2pipe MJPEG). Это надежно и относительно легково на ARM.
- Опционально доступен бэкенд OpenCV (`cv2.VideoCapture`) с JPEG-энкодингом в Python (тяжелее; не рекомендуется на слабых платах).

Быстрый старт
-------------

1) Пакеты ОС:

```bash
sudo apt update
sudo apt install -y ffmpeg v4l-utils python3-venv python3-pip
```

2) Виртуальное окружение и зависимости Python:

```bash
cd /workspace
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

3) Проверка узла камеры и форматов:

```bash
v4l2-ctl -d /dev/video0 --all | cat
v4l2-ctl -d /dev/video0 --list-formats-ext | cat
```

Ищите `MJPG` (MJPEG) или `YUYV`, а также доступные разрешения/кадровые частоты.

4) Запуск сервера (ffmpeg бэкенд):

```bash
python3 stream_ov5640.py --device /dev/video0 --width 1280 --height 720 --fps 15 --input-format mjpeg --port 8080
```

Откройте `http://<board-ip>:8080/` в браузере. Чистый MJPEG-стрим доступен по `/mjpeg`.

Если сенсор не отдает `mjpeg`, попробуйте `--input-format yuyv422` (тогда ffmpeg перекодирует в MJPEG и нагрузка на CPU вырастет):

```bash
python3 stream_ov5640.py --input-format yuyv422
```

5) Опционально: OpenCV-бэкенд

Раскомментируйте `opencv-python` в `requirements.txt`, установите и запустите:

```bash
pip install opencv-python
python3 stream_ov5640.py --backend opencv --device /dev/video0 --width 1280 --height 720 --fps 15
```

Полезные команды v4l2-ctl
-------------------------

```bash
# Список всех контролов
v4l2-ctl -d /dev/video0 --list-ctrls | cat

# Установка формата/частоты (применяется при следующем открытии стрима)
v4l2-ctl -d /dev/video0 --set-fmt-video=width=1280,height=720,pixelformat=MJPG
v4l2-ctl -d /dev/video0 --set-parm=15

# Экспозиция/усиление (зависят от драйвера)
v4l2-ctl -d /dev/video0 --set-ctrl=exposure_auto=1
v4l2-ctl -d /dev/video0 --set-ctrl=exposure_absolute=200
v4l2-ctl -d /dev/video0 --set-ctrl=gain=16

# Баланс белого
v4l2-ctl -d /dev/video0 --set-ctrl=white_balance_automatic=0
v4l2-ctl -d /dev/video0 --set-ctrl=white_balance_temperature=4500
```

Примечание: точные имена контролов зависят от версии ядра/драйвера. Смотрите `--list-ctrls`.

systemd (автозапуск)
--------------------

Пример сервиса в `systemd/ov5640-mjpeg.service`.

```bash
sudo cp systemd/ov5640-mjpeg.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable ov5640-mjpeg.service
sudo systemctl start ov5640-mjpeg.service
sudo systemctl status ov5640-mjpeg.service | cat
```

Устранение неполадок
--------------------

- Если черный экран — проверьте шлейф и CSI-разъем.
- Убедитесь, что устройство существует: `/dev/video0` (иногда `/dev/video1`).
- Проверьте форматы: `v4l2-ctl --list-formats-ext` и используйте `--input-format mjpeg`, если доступно.
- Если `ffmpeg` не открывает устройство — его держит другой процесс.
- Для стабильности фиксируйте формат перед стартом: `v4l2-ctl --set-fmt-video ...`.
- Слишком высокая нагрузка CPU? Понизьте разрешение/FPS или используйте `--input-format mjpeg`.

Безопасность
------------

Сервер слушает `0.0.0.0` без авторизации. Для внешних сетей ограничьте доступ фаерволом или используйте прокси с аутентификацией.

Лицензия
--------

MIT

 
## Добрый день меня зовут Дмитрий Реута, я занимаюсь web разработкой, программированием и UX/UI дизайном.

* 🌍  Я живу в ближайшем подмосковье, г.Ногинск
* 📃  Скачать резюме в формате pdf: [Веб разработчик](https://hh.ru/resume_converter/%D0%A0%D0%B5%D1%83%D1%82%D0%B0%20%D0%94%D0%BC%D0%B8%D1%82%D1%80%D0%B8%D0%B9%20%D0%A1%D0%B5%D1%80%D0%B3%D0%B5%D0%B5%D0%B2%D0%B8%D1%87.pdf?hash=b8b8fab8ff0c5d000f0039ed1f63546e543070&type=pdf&hhtmSource=resume&hhtmFrom=resume_list)
* 🖥️  Мое портфолио(ux/ui): [reut.online](http://reut.online)
* ✉️  Связатся со мной: [reutadm@gmail.com](mailto:reutadm@gmail.com)
* 🧠  Программирую/проектирую устройства на основе микроконтроллеров esp32/atmel, linux devboards в свободное время. 
* 🤝  Открыт для сотрудничества в интересных проектах 

[![My Skills](https://skillicons.dev/icons?i=js,html,css,sass,nodejs,npm,webpack,gulp,yarn,jquery,tailwind,vue,vuetify,astro,bootstrap,python,flask,docker,github,webflow,ps,figma,vscode,bash,apple,linux,debian,cpp,arduino,raspberrypi)](https://skillicons.dev)
