# Agent functions

Server: `https://clinic-front-desk-kipps.vercel.app`. Every API function sends header `X-Clinic-Token` (the value lives in Vercel and in Kipps, never in this repo). Method POST for all four.

## Built-in functions

| Name | Kipps type | Settings |
| --- | --- | --- |
| `manage_contact` | Manage Contact | Allowed fields: patient_name, relation, reason, language, stage, appointment_at. Description: "At the start of every chat, view this contact to get the patient's phone number, name and any upcoming appointment. Update patient_name, relation, reason or language when the patient tells you. Never change stage or appointment_at." |
| `assign_to_human_agent` | Assign to Human Agent | Specific Person: the clinic owner. Description: "Call last in every emergency or routine handoff, after clinic_handoff_log." |
| `tag_opted_out` | Tag Contact | Tag: opted-out. When: "The patient sends STOP or asks not to receive messages." |
| `notify_doctor` | Send WhatsApp Notification | Template clinic_staff_alert to the doctor's number; {{1}} patient name, {{2}} phone, {{3}} the patient's words. When: "Every emergency handoff." (Added once Meta approves the template.) |

## API functions

### `clinic_enquiry` → `/kipps/enquiry`
When: the patient wants an appointment or a visit ("book", "appointment", "slot irukka", "doctor paakanum", "naalai varalama", "நேரம் வேண்டும்") or describes a health problem. Returns safety, three numbered slots and a suggested reply.

| Attribute | Type | Required | Meaning |
| --- | --- | --- | --- |
| phone | string | yes | Patient's WhatsApp number from manage_contact |
| message | string | yes | The patient's latest message, word for word |
| intent | string | yes | appointment or faq |
| name | string | no | WhatsApp sender's name |
| patient_name | string | no | Name of the person the visit is for |
| relation | string | no | Self, Child, Parent, Spouse or Other |
| reason | string | no | Reason for the visit in a few words |
| preferred_slot | string | no | Preferred day or time in their words |
| doctor | string | no | Any, Dr Rao or Dr Nandini |
| language | string | no | ta, tanglish or en |

### `clinic_book` → `/kipps/book`
When: the patient picks one of the offered slots. Attributes: phone (required), slot (required, the number 1, 2 or 3 they chose), patient_name.

### `clinic_manage_appointment` → `/kipps/appointment`
When: the patient wants to confirm, reschedule or cancel, or taps Confirm, Reschedule or Cancel on a reminder. Attributes: phone (required), action (required: confirm, reschedule or cancel), slot (the new slot number, for a reschedule).

### `clinic_handoff_log` → `/kipps/handoff`
When: right before every human handoff. Attributes: phone, kind (required: emergency or routine), reason (the patient's words), summary (one line for the staff).
