# ติดตั้งแดชบอร์ดบน Cloudflare Workers (ฟรี ไม่ต้องใช้บัตร)

หลังติดตั้ง แดชบอร์ดจะทำงานตลอด 24 ชม. โดยไม่ต้องเปิดคอม และจดเลขมิเตอร์ทุก 10 นาที (รวมตอนเที่ยงคืน)
เปิดดูได้จากมือถือที่ `https://tuya-dashboard.<ชื่อของคุณ>.workers.dev` โดยต้องใส่รหัสผ่าน

ทำบนคอม Windows **ครั้งเดียว** ใช้เวลาประมาณ 15–20 นาที หลังจากนั้นปิดคอมได้

---

## 1. สมัคร Cloudflare

1. เข้า https://dash.cloudflare.com/sign-up แล้วสมัครด้วยอีเมล (ไม่ต้องใช้บัตร) จากนั้นยืนยันอีเมล
2. ไม่ต้องเพิ่มเว็บไซต์หรือโดเมน ข้ามขั้นนั้นไปได้

## 2. ติดตั้ง Node.js บนคอม

เปิด **PowerShell** แล้วรัน:

```powershell
winget install OpenJS.NodeJS.LTS
```

ถ้าไม่มี winget ให้ดาวน์โหลดตัวติดตั้ง **LTS** จาก https://nodejs.org/
ติดตั้งเสร็จแล้ว**ปิด PowerShell แล้วเปิดใหม่** จากนั้นพิมพ์ `node -v` ถ้าขึ้นเลขเวอร์ชันแปลว่าติดตั้งสำเร็จ

## 3. เตรียมไฟล์

แตก zip ล่าสุดทับโฟลเดอร์ `smartLifeThamHouse` เดิม จะได้โฟลเดอร์ย่อย **`cloudflare`** เพิ่มเข้ามา
จากนั้นใน PowerShell:

```powershell
cd "C:\Users\USER\OneDrive\Desktop\SmartLifeThamHouse\smartLifeThamHouse\cloudflare"
Get-ChildItem -Recurse .. | Unblock-File
npm install
```

## 4. เชื่อม Cloudflare กับคอม

```powershell
npx wrangler login
```

เบราว์เซอร์จะเปิดหน้า Cloudflare ให้กด **Allow** แล้วกลับมาที่ PowerShell

## 5. สร้างฐานข้อมูล (สำหรับเก็บประวัติค่าไฟ)

รันทีละบรรทัด:

```powershell
npx wrangler d1 create tuya-dashboard
```

คำสั่งนี้จะแสดงบรรทัด `database_id = "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"` ให้คัดลอกรหัสในเครื่องหมายคำพูด
(ดูย้อนหลังได้ด้วย `npx wrangler d1 list` ในคอลัมน์ uuid) แล้วรัน (แทน `วางรหัสตรงนี้` ด้วยรหัสที่คัดลอกมา):

```powershell
$id = "วางรหัสตรงนี้"
$t = [IO.File]::ReadAllText("$PWD\wrangler.toml"); [IO.File]::WriteAllText("$PWD\wrangler.toml", ($t -replace 'database_id = ".*"', "database_id = `"$id`""))
Select-String database_id wrangler.toml
```

บรรทัดสุดท้ายต้องแสดง `database_id = "..."` ที่มีรหัสครบ
(หรือเปิดไฟล์ด้วย `notepad wrangler.toml` แล้วแก้บรรทัด `database_id` เองก็ได้)

## 6. ส่งโปรแกรมขึ้น Cloudflare

```powershell
npx wrangler deploy
```

- ถ้าถามให้ตั้งชื่อ **workers.dev subdomain** ให้ตั้งชื่อภาษาอังกฤษ เช่น `thamhouse`
- เมื่อเสร็จจะแสดง URL เช่น `https://tuya-dashboard.thamhouse.workers.dev` จดไว้

## 7. ใส่คีย์ Tuya และตั้งรหัสผ่าน

รันทีละคำสั่ง แต่ละคำสั่งจะถาม **Enter a secret value** ให้วางค่าแล้วกด Enter
(ตอนพิมพ์หรือวางจะไม่เห็นตัวอักษรบนจอ เป็นเรื่องปกติ)

```powershell
npx wrangler secret put TUYA_ACCESS_ID
npx wrangler secret put TUYA_ACCESS_KEY
npx wrangler secret put DASHBOARD_PASSWORD
```

- `TUYA_ACCESS_ID` และ `TUYA_ACCESS_KEY` ใช้ค่าเดียวกับใน `config.json`
- `DASHBOARD_PASSWORD` ให้ตั้งรหัสผ่านใหม่อย่างน้อย 8 ตัวอักษร ใช้เข้าแดชบอร์ด (ชื่อผู้ใช้คือ `admin`)

คีย์จะถูกเก็บแบบเข้ารหัสใน Cloudflare ไม่ได้อยู่ในไฟล์ใดๆ

## 8. ย้ายประวัติค่าไฟจากคอม (ถ้ามี `energy_log.json`)

```powershell
uv run import-energy-log.py ..\energy_log.json import.sql
npx wrangler d1 execute tuya-dashboard --remote --file=import.sql
```

## 9. เปิดใช้งาน

1. เปิด URL จากขั้นตอนที่ 6 บนมือถือ แล้วใส่ `admin` กับรหัสผ่าน
2. **เลือกอุปกรณ์ "วัดไฟบ้าน" หนึ่งครั้ง** (ถ้าทำขั้นที่ 8 แล้ว ระบบจะจดเลขมิเตอร์ต่อเองทันที)
3. เช็คที่ "ตั้งค่าอัตราค่าไฟ" ว่าวันจดมิเตอร์เป็น **16**
4. **ปิดตัวที่รันบนคอม** (`Ctrl + C`) ไม่ต้องใช้แล้ว

---

## คำสั่งที่ใช้บ่อย (รันในโฟลเดอร์ `cloudflare`)

| ต้องการ | คำสั่ง |
|---|---|
| อัปเดตโปรแกรม (หลังแตก zip ใหม่) | `npx wrangler deploy` |
| เปลี่ยนรหัสผ่าน | `npx wrangler secret put DASHBOARD_PASSWORD` |
| เปลี่ยนคีย์ Tuya | `npx wrangler secret put TUYA_ACCESS_KEY` |
| ดู log สด | `npx wrangler tail` |

เวลาอัปเดตโปรแกรม ห้ามเขียนทับไฟล์ `wrangler.toml` ที่มี database_id แล้ว
ถ้าเผลอเขียนทับ ให้รันคำสั่งชุดที่สองในขั้นตอนที่ 5 ซ้ำ (ใช้รหัสจาก `npx wrangler d1 list`)

## แก้ปัญหา

| อาการ | วิธีแก้ |
|---|---|
| หน้าเว็บขึ้น "ยังไม่ได้ตั้ง DASHBOARD_PASSWORD" | ทำขั้นตอนที่ 7 (รหัสผ่านต้องยาว 8 ตัวอักษรขึ้นไป) |
| แถบเหลือง "ยังไม่ได้ตั้ง TUYA_ACCESS_ID" | ทำขั้นตอนที่ 7 ให้ครบทั้ง 3 คำสั่ง |
| `npx` ไม่รู้จักคำสั่ง | ปิด PowerShell แล้วเปิดใหม่หลังติดตั้ง Node.js |
| ขึ้น `running scripts is disabled` | รัน `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` แล้วลองใหม่ |
| deploy แล้วขึ้น error เรื่อง `database_id` | ทำคำสั่งชุดที่สองในขั้นตอนที่ 5 ใหม่ |
| ค่าไม่ตรงกับแอป หรือการ์ดว่าง | เปิดลิงก์ "ดูคำตอบดิบจาก Tuya (debug)" ท้ายหน้า แล้วส่งให้ดู |

## ข้อควรรู้

- แพ็กเกจฟรีของ Cloudflare Workers รองรับประมาณ 100,000 คำขอต่อวัน การเปิดหน้าเว็บทิ้งไว้ที่ 10 วินาทีใช้ประมาณ 8,640 ครั้งต่อวัน
  ฐานข้อมูล D1 แบบฟรีมีพื้นที่และจำนวนครั้งเขียนเหลือเฟือสำหรับงานนี้ (ตัวเลขอาจเปลี่ยน ดูหน้า pricing ของ Cloudflare)
- เวลาที่ใช้ตัดวันกำหนดไว้เป็นเวลาไทย (`TZ_OFFSET_MINUTES = "420"` ใน `wrangler.toml`)
- โควตา API ของ Tuya Trial: ระบบจดเลขมิเตอร์ใช้ประมาณ 300 ครั้งต่อวัน และอย่าลืมต่ออายุ IoT Core Trial
