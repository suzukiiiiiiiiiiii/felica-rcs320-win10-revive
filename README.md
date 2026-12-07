# felica-rcs320-win10-revive

Sony VAIO 付属キーボード **VGP-UKB1JP** や初代 PaSoRi **RC-S320**（`USB\VID_054C&PID_01BB`）など、公式サポートが終了した古い FeliCa ポートを **Windows 10 / 11 (64bit)** 上で復活させ、Python（標準ライブラリのみ）で Suica 残高・利用履歴・駅名をリアルタイム表示するためのツール群です。

> **⚠️ 注意・免責事項**
> - 本リポジトリのスクリプトは個人の検証・学習目的で作成したものです。ご利用は自己責任でお願いします。
> - 旧「NFCポートソフトウェア」の公式インストーラ（`setup.exe`）には過去の脆弱性情報等が出ているため、**インストーラ自体は実行せず**、付属の展開スクリプトで内部の署名済みドライバ・DLLのみを抽出して使用することを前提としています。
> - ソニー製バイナリ（`NFCPortWithDriver.exe` / ドライバ / `felica.dll` 等）および外部配布の `StationCode.csv` は再配布を避けるため本リポジトリには含まれていません。下記手順に従って各自で取得してください。

---

## ファイル構成

| ファイル | 役割 |
| :--- | :--- |
| `extract_is_cab.py` | InstallShield v23 (`ISc(`) 自己解凍インストーラを外部ツールなしで展開・MD5検証する Python スクリプト |
| `install_driver.ps1` | 抽出した Windows 10 x64 用 WHQL 署名付きドライバ（`DDPU_Win10_64_Usb_Driver\sonyddpu.inf`）を `pnputil` で登録する補助スクリプト |
| `felica_reader.py` | 抽出した 64bit `felica.dll`＋`rw.dll` をレジストリ無汚染でロードし、Suica の残高・履歴（`0x090F`）・駅名を解析するモジュール |
| `read_suica.py` | CLI からリーダー疎通確認や Suica 残高・利用履歴テーブルを表示するテストスクリプト |
| `felica_monitor.py` | 常駐待機し、カードをかざした瞬間に画面右下へ残高・利用履歴をポップアップする `tkinter` 製アプリ（伏せ字トグル・自動最小化・ピン留め付き） |
| `start_felica_monitor.bat` | コンソール窓なし（`pyw`）・最小化待機モードで `felica_monitor.py` を起動するバッチファイル |

---

## 動作環境

- **OS**: Windows 10 / 11 (64bit)
- **Python**: Python 3.10+ (64bit版、`py` / `pyw` コマンドが使える状態)
  - 外部 `pip` パッケージ不要（`ctypes` / `tkinter` / `zlib` 等、標準ライブラリのみ）

---

## セットアップ手順

### 1. 旧「NFCポートソフトウェア Ver.5.4.8.6」の取得

`USB\VID_054C&PID_01BB` に対応していた Ver.5.4.8.6 のアーカイブ（`NFCPortWithDriver.exe`）を入手し、このリポジトリのルートフォルダに配置してください。

- ソニー旧配布URL（参考）: `https://www.sony.co.jp/Products/felica/consumer/support/download/driver/PaSoRiDriver/5486/NFCPortWithDriver.exe`
- Wayback Machine スナップショット（例）: `https://web.archive.org/web/20240820131120/https://www.sony.co.jp/Products/felica/consumer/support/download/driver/PaSoRiDriver/5486/NFCPortWithDriver.exe`
- 検証済み SHA-256:
  ```text
  9AA0BD665D798452C32F06224CBD9CE56D9A3A075181A36EEB24E96947DAA9C0
  ```
  > **重要**: ダウンロードした `.exe` はダブルクリックして**実行しないでください**。次の手順で中身だけを抽出します。

PowerShell でハッシュ値を確認する場合：

```powershell
Get-FileHash .\NFCPortWithDriver.exe -Algorithm SHA256
```

### 2. Python スクリプトでドライバと DLL を抽出

```powershell
py .\extract_is_cab.py
```

外部の解凍ソフトなしで `extracted\Disk1\` と `extracted\groups\` に展開され、内部の MD5 検証（361ファイル）が実行されます。

### 3. Windows 10 (64bit) WHQL 署名付きドライバの適用

**管理者として実行** した PowerShell またはコマンドプロンプトで以下を実行します（`DDPU_Win10_64_Usb_Driver` 内には Microsoft WHQL SHA-256 署名付きの `sonyddpu.cat` が含まれているため、テスト署名モードへの切り替えは不要です）。

```powershell
pnputil /add-driver ".\extracted\groups\DDPU_Win10_64_Usb_Driver\sonyddpu.inf" /install
```

（または管理者 PowerShell で `.\install_driver.ps1` を実行しても同じ処理＋ログ出力を行います）

適用後、以下のようにデバイスが `OK` になっていれば成功です：

```powershell
Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like '*VID_054C&PID_01BB*' }
```

### 4. 駅名変換用データ `StationCode.csv` の取得（任意）

乗車駅・降車駅を日本語で表示したい場合は、オープンデータの `StationCode.csv` をリポジトリ直下に保存します。
（※ Excel 等で開く際の文字化けを防ぐため、UTF-8 BOM 付きで保存するのがおすすめです）

```powershell
$csv = (Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/MasanoriYONO/StationCode/master/StationCode.csv' -UseBasicParsing).Content
[System.IO.File]::WriteAllText("$PWD\StationCode.csv", $csv, [System.Text.UTF8Encoding]::new($true))
```

---

## 使い方

### 疎通チェック（カードなし）

```powershell
py .\read_suica.py --check-only
```

`open_reader_writer_auto() -> OK` と表示されれば、ドライバとポータブル `felica.dll` の準備は完了です。

### CLI で Suica 残高・利用履歴を読む

```powershell
py .\read_suica.py
```

### 常駐ポップアップモニターを起動する

`start_felica_monitor.bat` をダブルクリックする（または以下を実行する）と、最小化待機で起動し、FeliCa ポートに Suica をかざした瞬間に画面右下へ残高・履歴がポップアップします。

```powershell
py .\felica_monitor.py
```

---

## ライセンス

本リポジトリ内の自作コードは [MIT License](LICENSE) のもとで公開しています。
展開対象となるソニー株式会社のソフトウェア・ドライバ、および `StationCode.csv` の権利・ライセンスは各著作権者に帰属します。
