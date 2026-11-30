# ติดตั้งแดชบอร์ดบน Google Cloud (e2-micro Free Tier)

หลังติดตั้ง แดชบอร์ดจะรันตลอด 24 ชม. จดเลขมิเตอร์เองทุก 10 นาทีและหลังเที่ยงคืนทุกวัน
และเปิดดูจากมือถือได้ทุกที่ผ่าน `https://<IP>.sslip.io` โดยต้องใส่รหัสผ่าน
ทั้งหมดทำผ่านเว็บเบราว์เซอร์ ไม่ต้องใช้ไฟล์คีย์ SSH

> **อ่านก่อน: เรื่องค่าใช้จ่าย**
> - Free Tier ครอบคลุม **e2-micro 1 เครื่อง** ใน **us-west1 / us-central1 / us-east1** ดิสก์ **Standard persistent disk ไม่เกิน 30 GB**
>   และข้อมูลขาออกเดือนละ 1 GB (แดชบอร์ดนี้ใช้น้อยกว่านั้นมาก)
> - **IP สาธารณะ (External IPv4) อาจมีค่าใช้จ่ายประมาณ 0.005 USD/ชม. หรือราว 3.65 USD/เดือน (~125 บาท)**
>   แหล่งข้อมูลแต่ละแห่งให้คำตอบไม่ตรงกัน ผมยืนยันจากหน้าราคาของ Google โดยตรงไม่ได้
>   ให้ตั้ง Budget alert (ขั้นตอนที่ 7) แล้วเช็คหน้า Billing หลังใช้ไป 2–3 วัน
> - ถ้าเลือกเครื่อง region หรือชนิดดิสก์ผิดจากที่บอกไว้ จะเสียเงิน ให้ทำตามขั้นตอนอย่างเคร่งครัด
> - ช่วงทดลองใช้ 90 วันแรก (เครดิต 300 USD) ค่าใช้จ่ายจะหักจากเครดิตก่อน
>   **พอหมดช่วงทดลองต้องกด Activate full account ไม่อย่างนั้นเครื่องจะหยุดทำงาน**

---

## 1. สมัครและสร้างโปรเจกต์

1. เข้า https://console.cloud.google.com/ ด้วยบัญชี Google แล้วสมัคร Free Trial ใส่บัตรเพื่อยืนยันตัวตน
2. ด้านบนซ้ายกดชื่อโปรเจกต์ → **New project** → ตั้งชื่อ เช่น `tuya-dashboard` → **Create** แล้วเลือกโปรเจกต์นั้น

## 2. สร้างเครื่อง

1. เมนู ☰ → **Compute Engine → VM instances** (ครั้งแรกต้องกด **Enable** API รอ 1–2 นาที)
2. กด **Create instance** แล้วตั้งค่าดังนี้

| หัวข้อ | ตั้งค่า |
|---|---|
| Name | `tuya-dashboard` |
| **Region** | **us-west1 (Oregon)** หรือ us-central1 / us-east1 เท่านั้น |
| Zone | อะไรก็ได้ |
| **Machine configuration** | **General purpose → E2 → e2-micro** (2 vCPU แบบแชร์, 1 GB memory) |
| **Boot disk** → Change | Operating system **Ubuntu**, Version **Ubuntu 24.04 LTS** (x86/64), **Boot disk type: Standard persistent disk**, Size **30 GB** แล้วกด Select |
| **Firewall** (ส่วน Networking) | ติ๊ก **Allow HTTP traffic** และ **Allow HTTPS traffic** |
| Data protection / Backups | เลือก **No backups** (ถ้ามีให้เลือก) |
| Observability / Ops Agent | เอาติ๊กออก (ไม่จำเป็น และกินแรมเครื่องเล็ก) |

3. ด้านขวาของหน้ามีค่าใช้จ่ายประมาณต่อเดือน ควรเห็นส่วนลด Free Tier ของ e2-micro
   ถ้าเห็นค่าดิสก์แพงผิดปกติ ให้เช็คว่าเลือก **Standard** persistent disk แล้ว
4. กด **Create** รอจนมีเครื่องหมายถูกสีเขียว แล้วจด **External IP** ไว้

## 3. เตรียมไฟล์บนคอม

1. เปิดโฟลเดอร์ `C:\Users\USER\OneDrive\Desktop\SmartLifeThamHouse\smartLifeThamHouse`
   ต้องมี `dashboard.py`, `dashboard.html`, `config.json` และโฟลเดอร์ `deploy`
   ถ้ามี `energy_log.json` ให้เก็บไว้ด้วย ข้อมูลค่าไฟที่บันทึกมาแล้วจะย้ายไปด้วย
2. ถ้าโฟลเดอร์อยู่ใน OneDrive แบบออนไลน์อย่างเดียว ให้คลิกขวา → **Always keep on this device** ก่อน
3. ถอยออกมาหนึ่งชั้น คลิกขวาที่โฟลเดอร์ `smartLifeThamHouse` → **Compress to ZIP file**
   จะได้ไฟล์ `smartLifeThamHouse.zip`

## 4. เข้าเครื่องและอัปโหลด

1. ในหน้า VM instances กดปุ่ม **SSH** ท้ายแถวของเครื่อง หน้าต่าง terminal จะเปิดในเบราว์เซอร์ (กด Authorize ถ้าถาม)
2. ในหน้าต่างนั้นกด **UPLOAD FILE** (มุมขวาบน) แล้วเลือก `smartLifeThamHouse.zip`
3. พิมพ์คำสั่งทีละบรรทัด:

```bash
sudo apt-get update && sudo apt-get install -y unzip
unzip smartLifeThamHouse.zip
cd smartLifeThamHouse
sed -i 's/\r$//' deploy/*.sh deploy/*.service   # กันปัญหาขึ้นบรรทัดแบบ Windows
bash deploy/setup-server.sh
```

ใช้เวลาประมาณ 3–5 นาที (เครื่องเล็ก) เมื่อเสร็จจะแสดง

```
เปิดแดชบอร์ด:  https://34-82-xx-xx.sslip.io
ชื่อผู้ใช้:      admin
รหัสผ่าน:       xxxxxxxxxxxxxxxx
```

**จดรหัสผ่านไว้** จากนั้นลบสำเนาคีย์ในไฟล์ที่อัปโหลด:

```bash
cd ~ && rm -f smartLifeThamHouse.zip smartLifeThamHouse/config.json
```

## 5. เปิดใช้งาน

1. เปิด `https://<IP>.sslip.io` จากมือถือ แล้วใส่ `admin` กับรหัสผ่าน
   (ครั้งแรกอาจต้องรอ 1–2 นาทีให้ระบบออกใบรับรอง HTTPS)
2. **เลือกอุปกรณ์ "วัดไฟบ้าน" หนึ่งครั้ง** หลังจากนั้นเซิร์ฟเวอร์จะจดเลขมิเตอร์ของอุปกรณ์นี้เองตลอด
3. เช็คที่ "ตั้งค่าอัตราค่าไฟ" ว่าวันจดมิเตอร์เป็น **16**
4. **ปิดตัวที่รันบนคอม** (`Ctrl + C`) ถ้ารันสองที่พร้อมกันจะเปลืองโควตา API ของ Tuya

## 6. ถ้า IP เปลี่ยน

IP แบบเริ่มต้น (ephemeral) จะคงเดิมตราบที่เครื่องเปิดอยู่ แต่อาจเปลี่ยนถ้ากด Stop แล้ว Start ใหม่
ถ้าเปลี่ยน ให้เข้า SSH แล้วรันสคริปต์ซ้ำเพื่อให้ได้ URL ใหม่ คีย์และรหัสผ่านเดิมยังอยู่:

```bash
cd ~/smartLifeThamHouse && bash deploy/setup-server.sh
```

(ถ้าลบโฟลเดอร์ไปแล้ว ให้อัปโหลด zip ใหม่ได้ โดยไม่ต้องมี config.json)

## 7. ตั้งเตือนค่าใช้จ่าย (สำคัญ)

1. เมนู ☰ → **Billing → Budgets & alerts → Create budget**
2. ตั้ง Amount เป็น **1 USD** และให้เตือนที่ 50%, 90%, 100%
3. Google จะส่งอีเมลเตือนถ้ามีค่าใช้จ่ายเกิดขึ้น (การเตือนไม่ได้หยุดการตัดเงิน แค่แจ้งให้รู้)
4. หลังใช้ไป 2–3 วัน ให้เข้า **Billing → Reports** เพื่อดูว่ามีค่าใช้จ่ายอะไรบ้าง โดยเฉพาะ External IP

---

## คำสั่งที่ใช้บ่อย (ใน SSH)

| ต้องการ | คำสั่ง |
|---|---|
| ดูสถานะ | `sudo systemctl status tuya-dashboard` |
| ดู log สด | `sudo journalctl -u tuya-dashboard -f` |
| แก้คีย์ / รหัสผ่าน | `sudo nano /opt/tuya-dashboard/config.json` แล้ว `sudo systemctl restart tuya-dashboard` |
| อัปเดตโปรแกรม | อัปโหลด zip ใหม่ (ไม่ต้องมี config.json) → `unzip -o smartLifeThamHouse.zip` → `cd smartLifeThamHouse && bash deploy/setup-server.sh` |

## แก้ปัญหา

| อาการ | วิธีแก้ |
|---|---|
| เปิดเว็บไม่ได้ (timeout) | หน้า VM → Edit → เช็คว่าติ๊ก Allow HTTP และ Allow HTTPS traffic แล้ว |
| ใบรับรองไม่ปลอดภัย | รอ 1–2 นาทีแล้วรีเฟรช ถ้ายังไม่หาย ดู `sudo journalctl -u caddy -n 50` |
| 502 Bad Gateway | ดู `sudo journalctl -u tuya-dashboard -n 50` (มักเกิดจากคีย์ใน config.json) |
| `unzip: cannot find` | ชื่อไฟล์ต้องตรง ใช้ `ls` ดูชื่อไฟล์ที่อัปโหลด |
