# Archivio Progetti ETS (KNX)

Raccolta ordinata dei progetti ETS per i clienti, con lista dei componenti, immagini e istruzioni passo-passo per il download e l'importazione.

## Quale progetto devo scaricare?

Confronta i codici qui sotto in base al **tipo di impianto/valigia** e ai **dispositivi inclusi**:

| Progetto | Ultima Versione | Componenti | Licenza ETS | Cosa contiene / Differenze |
| :--- | :--- | :---: | :---: | :--- |
| [ED-DOM-HOME](projects/ED-DOM-HOME/README.md) | `V2.2` | 5 | Demo / Lite | **Kit Domotica Home / Residenziale base**: gestione luci dimmerabili (Dimmer Master 2 canali), pulsantiere System M / Dynamic Labeling, pannello Touch 4'' e interfaccia USB. Ideale per iniziare o per dimostrazioni residenziali.<br><sub>**Dispositivi:** SpaceLogic KNX USB Interface DIN Rail, SpaceLogic KNX, Secure, Dimmer Master 2 channel, Push-button Pro T, System M (+ altri 2)</sub> |
| [ED-DOM-KNXDALI](projects/ED-DOM-KNXDALI/README.md) | `V2` | 3 | Demo / Lite | **Modulo Illuminazione KNX-DALI**: specifico per controllo illuminazione DALI con DALI Gateway Pro, pulsantiera Multitouch Pro e sensore di presenza/luminosità ARGUS + IR.<br><sub>**Dispositivi:** SpaceLogic KNX DALI Gateway Pro, Multitouch Pro System M, KNX ARGUS Presence with light control + IR</sub> |
| [ED-DOM-STUDENT](projects/ED-DOM-STUDENT/README.md) | `V1.1` | 14 | ETS Lite | **Banco Didattico Completo (Student / Multi-linea)**: impianto completo su 2 linee (1.1 e 1.2) con Switch, DALI, Touch 4'', Presenza, Termoregolazione (Valvole + Fan Coil), Stazione Meteo e Sensore Qualità Aria. Richiede **ETS Lite** (14 dispositivi).<br><sub>**Dispositivi:** SpaceLogic KNX USB Interface DIN Rail, SpaceLogic KNX Switch Master, SpaceLogic KNX DALI Gateway Pro (+ altri 10)</sub> |
| [ED-DOM-TAP](projects/ED-DOM-TAP/README.md) | `V1` | 1 | Demo / Lite | **Modulo Singolo Tapparelle / Avvolgibili**: progetto minimale con 1 solo attuatore da incasso Blind/Switch 2 canali con 3 ingressi.<br><sub>**Dispositivi:** SpaceLogic KNX FM Blind/Switch Act. 2g with 3 inputs</sub> |

### Legenda Licenze ETS
- **Demo / Lite** (fino a 5 dispositivi): apribile anche con **ETS Demo** gratuita.
- **ETS Lite** (6–20 dispositivi): richiede almeno **ETS Lite** (non apribile con la versione Demo).
- **ETS Professional** (oltre 20 dispositivi): richiede **ETS Professional**.

## Come scaricare e importare un progetto in ETS (Guida Passo-Passo)

1. **Scegli il progetto** nella tabella sopra e clicca sul suo nome (es. `ED-DOM-HOME`).
2. Nella sezione **Versioni Archiviate** (o nel box di importazione), clicca sul file `.knxproj` più recente (quello più in alto nella lista).
3. Nella pagina che si apre su GitHub, clicca sul pulsante **Download raw file** (icona con la freccia verso il basso in alto a destra) per salvare il file sul tuo PC.
4. Apri **ETS** sul tuo computer.
5. Nella schermata iniziale clicca su **Importa Progetto** (oppure dal menu **Progetti** → **Importa**).
6. Seleziona il file `.knxproj` appena scaricato.
7. Quando ETS chiede la password del progetto, digita **`0000`** e conferma.

---
_Ultimo aggiornamento automatico: 27/11/2026 17:02_
