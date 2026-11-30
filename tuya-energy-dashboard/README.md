# แดชบอร์ดมิเตอร์ไฟบ้าน (Tuya / Smart Life)

แสดงกำลังไฟ (W), แรงดัน (V), กระแส (A), พลังงานสะสม (kWh) และค่าทั้งหมดที่อุปกรณ์รายงาน
พร้อมกราฟย้อนหลังที่อัปเดตทุก 5 วินาทีถึง 1 นาที

```
เบราว์เซอร์  ──►  dashboard.py (127.0.0.1:8765)  ──►  Tuya Cloud OpenAPI
                  เซ็นคำขอด้วย Access Secret
```

ต้องมีเซิร์ฟเวอร์ตัวกลาง เพราะทุกคำขอไป Tuya ต้องเซ็นด้วย Access Secret
ซึ่งไม่ควรอยู่ในหน้าเว็บ และเบราว์เซอร์เรียก Tuya API ตรงๆ ไม่ได้อยู่แล้ว
เซิร์ฟเวอร์เปิดรับเฉพาะเครื่องนี้ (127.0.0.1) และใช้แค่ Python มาตรฐาน

## เริ่มใช้งาน (Windows)

1. ต้องมี `uv` (ติดตั้งไว้แล้วตอนตั้ง MCP) หรือ Python 3.9 ขึ้นไป
2. **ลองโหมดสาธิตก่อน**: ดับเบิลคลิก `start-demo.bat`
3. ใช้ข้อมูลจริง:
   - คัดลอก `config.example.json` เป็น `config.json`
   - ใส่ `TUYA_ACCESS_ID` และ `TUYA_ACCESS_KEY` (Access Secret) จากหน้า Overview ของ Cloud Project
   - `TUYA_API_ENDPOINT` ต้องตรงกับ Data Center ของโปรเจกต์

     | Data Center | Endpoint |
     |---|---|
     | Western America | `https://openapi.tuyaus.com` |
     | Central Europe | `https://openapi.tuyaeu.com` |
     | India | `https://openapi.tuyain.com` |
     | China | `https://openapi.tuyacn.com` |

   - ดับเบิลคลิก `start-dashboard.bat` เบราว์เซอร์จะเปิด http://127.0.0.1:8765 ให้เอง

`config.json` มีความลับอยู่ อย่าแชร์หรือ commit ไฟล์นี้ (ไฟล์อยู่ใน `.gitignore` แล้ว)

## ตัวเลือก

| ค่าใน config.json / ตัวแปร env | ความหมาย |
|---|---|
| `DEVICE_IDS` | ถ้าดึงรายการอุปกรณ์ไม่ได้ ให้ใส่ Device ID เอง คั่นด้วย `,` (ดูได้ในแท็บ Devices ของ Cloud Project) |
| `PORT` | พอร์ต ค่าเริ่มต้น 8765 |

สั่งจาก command line ได้: `uv run dashboard.py --port 9000 --no-browser`

## อุปกรณ์ที่รองรับ

อ่านค่าจากรหัส (DP code) ที่พบบ่อย และใช้ unit/scale จาก specification ของอุปกรณ์

- ปลั๊กและรางปลั๊กวัดไฟ: `cur_power`, `cur_voltage`, `cur_current`, `add_ele`
- มิเตอร์รางปีกนก (zndb): `phase_a` (ถอดรหัส base64 เป็น V/A/W), `forward_energy_total`
- ถ้ามี `power_factor` จะแสดงเพิ่มขึ้นมา

ค่าอื่นๆ ทั้งหมดดูได้ในตาราง "ค่าทั้งหมดที่อุปกรณ์รายงาน"

## ข้อควรรู้

- **ความเรียลไทม์ขึ้นกับอุปกรณ์** อุปกรณ์หลายรุ่นส่งค่าขึ้น Cloud เฉพาะตอนค่าเปลี่ยนเกินเกณฑ์
  หรือส่งเป็นรอบ ดึงถี่กว่านั้นก็ได้ค่าเดิม
- **โควตา Trial** แพ็กเกจ IoT Core Trial จำกัดจำนวนครั้งเรียก API ต่อเดือน
  หน้าเว็บหยุดดึงข้อมูลเมื่อสลับไปแท็บอื่น และเซิร์ฟเวอร์รวมคำขอที่มาห่างกันไม่ถึง 3 วินาทีเป็นครั้งเดียว
  ถ้าเปิดทิ้งไว้ทั้งวัน ให้ตั้งเป็น 30 วินาทีหรือ 1 นาที และอย่าลืมต่ออายุ Trial
- `add_ele` บางรุ่นเป็นค่าพลังงานที่เพิ่มขึ้นต่อรอบ ไม่ใช่ยอดรวม
- ประวัติกราฟ (สูงสุด 720 จุด / 24 ชม.) เก็บใน localStorage ของเบราว์เซอร์เท่านั้น

## แก้ปัญหา

| อาการ | สาเหตุและวิธีแก้ |
|---|---|
| `ขอ token ไม่สำเร็จ` / `sign invalid` | Access ID / Secret ผิด หรือ endpoint ไม่ตรง Data Center |
| `permission deny` | เปิด IoT Core และ Smart Home API ในหน้า Service API ของโปรเจกต์ หรือ Trial หมดอายุ |
| `ดึงรายการอุปกรณ์ไม่ได้` | ใส่ `DEVICE_IDS` ใน config.json |
| ค่าเป็น `–` | อุปกรณ์ไม่ได้รายงานรหัสนั้น ดูชื่อรหัสจริงในตารางด้านล่างของหน้า |
