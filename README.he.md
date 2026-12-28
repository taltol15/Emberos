<div dir="rtl">

# EmberOS

**הופכים כל מסך לאווירה.**

EmberOS הופך Raspberry Pi 4 וטלוויזיה לאח בוערת (או לגשם, או לכל סצנה בלולאה). המכשיר עולה
ישר לווידאו במסך מלא עם סאונד, ושולטים בו מכל טלפון ברשת הביתית. בלי ענן, בלי חשבון, בלי
פרסומות ובלי מעקב.

[English](README.md)

> **מצב: גרסת תצוגה מוקדמת (0.2).** נבדק אצל היוצר על Raspberry Pi 4 Model B אחד: הניגון
> (1080p30, H.264, פענוח בחומרה) ודף הניהול עובדים. התכונות החדשות (הגדרות מכשיר, הגדרת Wi-Fi,
> HTTPS, קובצי סצנה, גיבוי, שעון) עוברות בדיקות אוטומטיות ושימוש של היוצר, אבל עוד לא עברו את כל
> רשימת בדיקות החומרה ([ROADMAP.md](ROADMAP.md)). עדיין אין קובץ מוכן לצריבה על כרטיס: מתקינים
> את EmberOS מעל Raspberry Pi OS (בערך רבע שעה). צפו לפינות לא מלוטשות ודווחו עליהן.

## מה יש

- **ניגון ישיר למסך** בעזרת mpv, בלי דפדפן ובלי שולחן עבודה. פענוח H.264 בחומרה ב-Pi 4, ולולאות
  רציפות עם מיזוג במעבר.
- **שומר ניגון**: בודק שהווידאו באמת מתקדם, מתאושש מקריסות, מתקיעות ומניתוק HDMI, ועובר
  לסצנה בטוחה כשצריך.
- **דף ניהול לטלפון** (עברית ואנגלית): סצנות, הפעלה/השהיה, עוצמה, התאמת תמונה, הדלקה וכיבוי
  של הטלוויזיה (HDMI-CEC, אם הטלוויזיה תומכת), ותזמון שבועי.
- **סרטונים שלכם**: מעלים סרטון מהטלפון, והמכשיר ממיר אותו ללולאה רציפה.
- **הגדרות מכשיר**: שם, אזור זמן, Wi-Fi, הפעלה מחדש וכיבוי, הכל מהדף.
- **שעון על המסך** (אופציונלי): כל הזמן, או לכמה שניות כל כמה דקות. תאריך בעברית או באנגלית. השעון זז מעט כדי שלא ייצרב במסכי OLED או פלזמה.
- **הפעלה ראשונה בלי רשת**: המכשיר פותח רשת Wi-Fi זמנית להגדרה ומציג את הסיסמה בטלוויזיה.
- **הום אסיסטנט** (אופציונלי): המכשיר מופיע בהום אסיסטנט לבד (MQTT), לאוטומציות ולשליטה מחוץ לבית דרך הום אסיסטנט.
- **HTTPS** עם תעודה ייחודית לכל מכשיר.
- **שיתוף סצנות** כקובצי `‎.emberscene`, גיבוי ושחזור של ההגדרות, ותצוגת אחסון.
- **פרטיות כברירת מחדל**: עובד רק ברשת הביתית, אין סיסמת ברירת מחדל (בהגדרה הראשונה מקלידים
  קוד שמופיע בטלוויזיה), SSH כבוי אלא אם הפעלתם, ואין חיבורים החוצה.

## מה צריך

| | Raspberry Pi (מומלץ) | מחשב רגיל (ניסיוני) |
|---|---|---|
| חומרה | Raspberry Pi 4 Model B, ‏2GB ומעלה | מחשב או מיני-PC של 64 ביט (x86-64) שיהיה מוקדש למסך |
| מערכת הפעלה | Raspberry Pi OS **Lite** ‏64 ביט (Trixie) | Debian 13 ‏("trixie"), **בלי שולחן עבודה** |
| עוד | ספק כוח USB-C ‏5.1V/3A, כרטיס microSD ‏16GB ומעלה (A1/A2), כבל micro-HDMI ל-HDMI | מסך HDMI או DisplayPort |
| נבדק | כן, על לוח אחד | **עוד לא נבדק על חומרה אמיתית** |

## הורדות

- **Raspberry Pi Imager** (צורב את מערכת ההפעלה על הכרטיס): <https://www.raspberrypi.com/software/>
- **Raspberry Pi OS Lite 64-bit**, אם רוצים להוריד לבד: <https://www.raspberrypi.com/software/operating-systems/>
- **Debian 13** למחשב רגיל (בחרו את המתקין הקטן "netinst"): <https://www.debian.org/download>
- **EmberOS** עצמו: המאגר הזה, או קובץ ההתקנה מדף [Releases](https://github.com/taltol15/emberos/releases) (הגרסה האחרונה: 0.2.0, תצוגה מוקדמת). קובץ מוכן לצריבה מתוכנן, אבל עוד לא קיים.

## התקנה על Raspberry Pi 4

1. ב-**Raspberry Pi Imager** בוחרים *Raspberry Pi 4*, ואז *Raspberry Pi OS (other)* ←
   **Raspberry Pi OS Lite (64-bit)**. בהגדרות קובעים שם מכשיר (למשל `emberos`), שם משתמש וסיסמה
   חזקה, Wi-Fi אם צריך, ו**מפעילים SSH**.
2. מכניסים את הכרטיס ל-Pi, מחברים את הטלוויזיה ליציאת ה-micro-HDMI **שליד חיבור החשמל**,
   מחברים חשמל ומחכים כשתי דקות.
3. ממחשב מתחברים עם `ssh <המשתמש-שלכם>@emberos.local` ומריצים:

<div dir="ltr">

```sh
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/taltol15/emberos.git
cd emberos
sudo ./scripts/install/install.sh
sudo reboot
```

</div>

4. אחרי ההפעלה מחדש מופיעה בטלוויזיה סצנה, ובפינה כתובת וקוד בן 6 ספרות. פותחים בטלפון (באותה
   רשת Wi-Fi) את `http://emberos.local`, מקלידים את הקוד ובוחרים סיסמה.

מדריך מלא (באנגלית): [docs/installation/install-on-raspberry-pi-os.md](docs/installation/install-on-raspberry-pi-os.md)

## התקנה על מחשב רגיל (ניסיוני)

EmberOS מצייר ישירות על המסך, ולכן המחשב צריך לעלות **בלי שולחן עבודה**. מומלץ מחשב או מיני-PC
פנוי: מתקינים Debian 13, ובשלב "Software selection" מורידים את הסימון משולחן העבודה ומסמנים
"SSH server". אחר כך:

<div dir="ltr">

```sh
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/taltol15/emberos.git
cd emberos
sudo ./scripts/install/install.sh
sudo reboot
```

</div>

מדריך מלא (באנגלית), כולל איך מעבירים מחשב Debian עם שולחן עבודה למצב טקסט:
[docs/installation/install-on-debian-pc.md](docs/installation/install-on-debian-pc.md)

## עדכון

<div dir="ltr">

```sh
cd ~/emberos
git pull
sudo ./scripts/install/install.sh
```

</div>

ההגדרות, הסיסמה והסצנות נשמרים.

## סרטונים

EmberOS מגיע רק עם סצנות בדיקה סינתטיות, כי אנחנו לא מפיצים סרטונים בלי זכויות. מוסיפים
סרטונים משלכם בדף הניהול (*הוספת סרטון*), והמכשיר ממיר אותם ללולאה רציפה. השתמשו בסרטונים
שצילמתם או שהרישיון שלהם מאפשר. לאתרי סרטונים חינמיים יש רישיונות משלהם, אז קראו אותם לפני
שמשתמשים.

## תיעוד, תרומה ואבטחה

כל התיעוד באנגלית ומרוכז ב-[README.md](README.md#documentation). דיווחי באגים, דיווחי חומרה ו-Pull
Requests מתקבלים בשמחה ([CONTRIBUTING.md](CONTRIBUTING.md)). בעיות אבטחה מדווחים בפרטיות לפי
[SECURITY.md](SECURITY.md), ולא ב-Issue פתוח.

## רישיון

הקוד של EmberOS ברישיון MIT ‏([LICENSE](LICENSE)). הוא רץ על Raspberry Pi OS / Debian ומשתמש
ב-mpv, ‏FFmpeg, ‏aiohttp ורכיבים נוספים, כל אחד ברישיון שלו
([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

EmberOS הוא פרויקט עצמאי, ואינו קשור ל-Raspberry Pi Ltd, ל-Debian או לכל חברה אחרת, ואינו
מאושר על ידן. "Raspberry Pi" הוא סימן מסחרי של Raspberry Pi Ltd.

</div>
