# ติดตั้งแดชบอร์ดบน Oracle Cloud Always Free

หลังติดตั้ง แดชบอร์ดจะรันตลอด 24 ชม. จดเลขมิเตอร์เองทุก 10 นาทีและหลังเที่ยงคืนทุกวัน
และเปิดดูได้จากมือถือทุกที่ผ่าน `https://<IP>.sslip.io` โดยต้องใส่รหัสผ่าน

ต้องเตรียม: บัตรเครดิตหรือเดบิต (Oracle ใช้ยืนยันตัวตน แพ็กเกจ Always Free ไม่ตัดเงิน)
และไฟล์ทั้งหมดในโฟลเดอร์ `smartLifeThamHouse` รวมถึงโฟลเดอร์ย่อย `deploy`

---

## 1. สมัคร Oracle Cloud

1. เข้า https://www.oracle.com/cloud/free/ แล้วกด **Start for free**
2. **Home Region** แนะนำ **Singapore** เพราะใกล้ไทย (เปลี่ยนภายหลังไม่ได้)
3. ยืนยันอีเมลและบัตร จากนั้นรอจนบัญชีพร้อมใช้งาน

## 2. สร้างเครื่อง (VM)

1. เมนู ☰ → **Compute → Instances → Create instance**
2. **Image**: กด Change image → **Canonical Ubuntu 24.04**
3. **Shape**: กด Change shape แล้วเลือกตัวที่มีป้าย *Always Free-eligible*
   - **VM.Standard.E2.1.Micro** (AMD) ตัวนี้พอสำหรับงานนี้ หรือ
   - **VM.Standard.A1.Flex** (Ampere) ตั้ง 1 OCPU / 6 GB
   - ถ้าขึ้น *Out of capacity* ให้ลองอีกตัว หรือรอแล้วลองใหม่
4. **Networking**: ใช้ค่าเริ่มต้น (สร้าง VCN และ public subnet ใหม่) ดูให้แน่ใจว่า **Assign a public IPv4 address** เปิดอยู่
5. **Add SSH keys**: เลือก **Generate a key pair for me** แล้วกด **Save private key**
   เก็บไฟล์ไว้ที่ `C:\Users\USER\.ssh\oracle.key` (ถ้ายังไม่มีโฟลเดอร์ `.ssh` ให้สร้างก่อน)
6. กด **Create** รอสถานะเป็น **Running** แล้วจด **Public IP address** ไว้

## 3. เปิดพอร์ต 80 และ 443

1. ในหน้า Instance กดลิงก์ **Subnet** → **Security Lists** → **Default Security List**
2. **Add Ingress Rules** 2 ครั้ง:

   | Source CIDR | IP Protocol | Destination Port Range |
   |---|---|---|
   | `0.0.0.0/0` | TCP | `80` |
   | `0.0.0.0/0` | TCP | `443` |

   พอร์ต 80 ใช้ตอนขอใบรับรอง HTTPS ส่วน 443 ใช้เปิดแดชบอร์ด

## 4. เชื่อมต่อจาก Windows

เปิด **PowerShell** แล้วรันทีละบรรทัด (แทน `IP` ด้วย Public IP ของเครื่อง)

```powershell
# ให้สิทธิ์ไฟล์คีย์เฉพาะตัวเอง (ssh จะไม่ยอมใช้คีย์ที่คนอื่นอ่านได้)
icacls "$env:USERPROFILE\.ssh\oracle.key" /inheritance:r /grant:r "$($env:USERNAME):(R)"

# ทดสอบเข้าเครื่อง (ครั้งแรกจะถาม yes/no ให้พิมพ์ yes) แล้วพิมพ์ exit เพื่อออก
ssh -i "$env:USERPROFILE\.ssh\oracle.key" ubuntu@IP
```

## 5. อัปโหลดไฟล์

ในโฟลเดอร์ต้องมี `dashboard.py`, `dashboard.html`, `config.json` และโฟลเดอร์ `deploy`
ถ้ามี `energy_log.json` จากคอม ให้ใส่ไว้ด้วย ข้อมูลค่าไฟที่เก็บมาแล้วจะย้ายไปต่อบนเครื่องใหม่

```powershell
scp -i "$env:USERPROFILE\.ssh\oracle.key" -r "C:\Users\USER\OneDrive\Desktop\SmartLifeThamHouse\smartLifeThamHouse" ubuntu@IP:~/dashboard
```

ถ้าไฟล์อยู่ใน OneDrive แบบ "ออนไลน์เท่านั้น" ให้คลิกขวาโฟลเดอร์ → **Always keep on this device** ก่อน

## 6. ติดตั้ง

```powershell
ssh -i "$env:USERPROFILE\.ssh\oracle.key" ubuntu@IP
```

เมื่อเข้าเครื่องแล้ว:

```bash
cd ~/dashboard
bash deploy/setup-oracle.sh
```

ใช้เวลาประมาณ 2–3 นาที เมื่อเสร็จจะแสดงผลแบบนี้

```
เปิดแดชบอร์ด:  https://203-0-113-10.sslip.io
ชื่อผู้ใช้:      admin
รหัสผ่าน:       xxxxxxxxxxxxxxxx
```

**จดรหัสผ่านไว้** สคริปต์จะคัดลอกคีย์ Tuya จาก `config.json` ที่อัปโหลดไปไว้ใน `/opt/tuya-dashboard/config.json`
ตั้งสิทธิ์ให้เฉพาะระบบอ่านได้ หลังจากนั้นลบสำเนาในโฟลเดอร์อัปโหลดได้:

```bash
rm ~/dashboard/config.json
```

## 7. เปิดใช้งาน

1. เปิด `https://<IP>.sslip.io` จากมือถือหรือคอม แล้วใส่ `admin` กับรหัสผ่าน
   (ครั้งแรกอาจต้องรอ 1–2 นาทีให้ Caddy ขอใบรับรอง HTTPS)
2. **เลือกอุปกรณ์ "วัดไฟบ้าน" หนึ่งครั้ง** หลังจากนั้นเซิร์ฟเวอร์จะจดเลขมิเตอร์ของอุปกรณ์นี้เองตลอด
3. เช็คที่ "ตั้งค่าอัตราค่าไฟ" ว่าวันจดมิเตอร์เป็น **16** (ค่าตั้งเป็นของแต่ละเบราว์เซอร์)
4. **ปิดตัวที่รันบนคอม** (`Ctrl + C`) ถ้ารันพร้อมกัน 2 ที่จะเปลืองโควตา API ของ Tuya เป็น 2 เท่า

---

## คำสั่งที่ใช้บ่อย (บนเครื่อง Oracle)

| ต้องการ | คำสั่ง |
|---|---|
| ดูสถานะ | `sudo systemctl status tuya-dashboard` |
| ดู log สด | `sudo journalctl -u tuya-dashboard -f` |
| แก้คีย์ / รหัสผ่าน | `sudo nano /opt/tuya-dashboard/config.json` แล้ว `sudo systemctl restart tuya-dashboard` |
| อัปเดตโปรแกรม | อัปโหลด `dashboard.py` / `dashboard.html` ใหม่ไปที่ `~/dashboard` (ข้อ 5) แล้วรัน `bash deploy/setup-oracle.sh` อีกครั้ง (คีย์และรหัสผ่านเดิมไม่หาย) |

## แก้ปัญหา

| อาการ | วิธีแก้ |
|---|---|
| เปิดเว็บไม่ได้ (timeout) | เช็ค Ingress Rules ข้อ 3 ว่ามีทั้งพอร์ต 80 และ 443 |
| ขึ้นว่าใบรับรองไม่ปลอดภัย | รอ 1–2 นาทีแล้วรีเฟรช ถ้ายังไม่ได้ ดู `sudo journalctl -u caddy -n 50` |
| ขึ้น 502 Bad Gateway | โปรแกรมไม่ทำงาน ให้ดู `sudo journalctl -u tuya-dashboard -n 50` (มักเกิดจากคีย์หรือรหัสผ่านใน config.json) |
| `Permission denied (publickey)` | ใช้ user `ubuntu` และไฟล์คีย์ที่ถูกต้อง และทำคำสั่ง icacls ในข้อ 4 แล้ว |

## ข้อควรรู้

- **Oracle อาจเรียกคืนเครื่อง Always Free ที่ใช้งานน้อยมาก** (ตามนโยบายเรื่อง idle instance)
  แดชบอร์ดนี้ใช้ CPU น้อยมาก จึงอาจเข้าข่าย ถ้าเครื่องหายไปให้สร้างใหม่ตามคู่มือนี้
  หรืออัปเกรดบัญชีเป็น Pay As You Go ซึ่งยังใช้ทรัพยากร Always Free ได้ฟรี และไม่โดนเรียกคืนเพราะ idle
  (ควรเช็คนโยบายล่าสุดของ Oracle ก่อน)
- โควตา API ของ Tuya Trial: เซิร์ฟเวอร์เรียก API ประมาณ 300 ครั้ง/วันจากการจดเลขมิเตอร์ บวกกับตอนเปิดหน้าเว็บดู
  ถ้าเปิดหน้าเว็บทิ้งไว้นาน ให้ตั้งความถี่อัปเดตเป็น 30 วินาทีขึ้นไป และอย่าลืมต่ออายุ IoT Core Trial
- รหัสผ่านอยู่ใน `/opt/tuya-dashboard/config.json` อย่าแชร์ URL พร้อมรหัสผ่าน
