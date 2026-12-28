"""キャンペーン集計アプリ共通のヘルパー・定数。
顧客マスターはkensaku（メンテナンス依頼アプリ）と同じスプレッドシートを参照する。"""
import io
import streamlit as st
import pandas as pd
import requests
import json
from datetime import timezone, timedelta, datetime

# 顧客マスター（A=加盟店名, B=顧客コード, C=顧客名, D=(未使用), E=加盟店コード）。
# 同じスプレッドシート内に拠点ごとのシート（gidが別）があり、ログイン中ユーザーの
# 拠点（ユーザーマスターB列）に応じて参照するgidを切り替える。
BRANCH_CUSTOMER_CSV = {
    "神戸中央店": "https://docs.google.com/spreadsheets/d/1AkMb1J2m3VZAIyMCKmr3T3E8-kJB0BDDdWQJuEn7YGc/gviz/tq?tqx=out:csv&gid=127347205",
    "京都中央店": "https://docs.google.com/spreadsheets/d/1AkMb1J2m3VZAIyMCKmr3T3E8-kJB0BDDdWQJuEn7YGc/gviz/tq?tqx=out:csv&gid=291761179",
    "大阪中央店": "https://docs.google.com/spreadsheets/d/1AkMb1J2m3VZAIyMCKmr3T3E8-kJB0BDDdWQJuEn7YGc/gviz/tq?tqx=out:csv&gid=788868615",
    "大阪北店": "https://docs.google.com/spreadsheets/d/1AkMb1J2m3VZAIyMCKmr3T3E8-kJB0BDDdWQJuEn7YGc/gviz/tq?tqx=out:csv&gid=734014298",
}

# キャンペーン入力データの保存先。
# （kensakuのGAS_URL／TARGET_SHEET_URLと同じ仕組み：doPostに action と
#  target_sheet_url、追加する行データ full_row を渡す）。
GAS_URL = "https://script.google.com/macros/s/AKfycbwIaXIXAc38xwezFvMv6B36VFIqkvoYG3iSabfivztodbqD8ETyZrLPnaRCKRct-PnLOg/exec"
CAMPAIGN_SHEET_URL = "https://docs.google.com/spreadsheets/d/1P_T6ZylVbu9FBK5HureFFMPz4wTujJOfB1FUgI8gaO4/edit?gid=0#gid=0"

JST = timezone(timedelta(hours=+9), 'JST')


def get_current_role():
    """ログイン中のユーザーの権限（app.pyのログイン処理でユーザーマスターF列から
    取得され st.session_state["user_role"] にセットされたもの）を返す。
    シート側の読み込み方によっては数値列が"2.0"のような文字列になってしまう
    ことがあるため、念のため前後の空白除去と末尾".0"の除去で正規化する。
    （kensaku: views/maint_common.py の get_current_role() と共通の実装・命名。
    将来1つの業務アプリに統合する際、権限判定ロジックをそのまま流用できるようにしている。
    未ログイン等で値が無い場合のデフォルトは、kensakuでは安全側として"0"＝全権限だが、
    このアプリは承認・金額を扱うため逆に安全側＝権限なし（""）のままにしている。）"""
    role = str(st.session_state.get("user_role", "")).strip()
    if role.endswith(".0"):
        role = role[:-2]
    return role


def post_to_gas(payload):
    if not GAS_URL:
        return {"status": "error", "message": "保存先が未設定です（GAS_URLが空）。管理者に設定を依頼してください。"}
    headers = {"Content-Type": "application/json"}
    try:
        response = requests.post(GAS_URL, data=json.dumps(payload), headers=headers, timeout=30)
        return response.json()
    except Exception as e:
        return {"status": "error", "message": str(e)}


@st.cache_data(ttl=15)
def read_csv_cached(url, **kwargs):
    """Google SheetsのCSVをキャッシュ付きで読み込む共通ヘルパー（15秒キャッシュ）。
    💡 pd.read_csv(url)はタイムアウトを指定できず、通信状況が悪いとリクエストが
    ハングしたまま返ってこなくなり、画面が「読み込み中」のまま固まって見える
    原因になっていた。requests.getで明示的にタイムアウトを設定してから
    pd.read_csvに渡すことで、一定時間で確実にエラーとして打ち切られるようにする。
    💡 呼び出し側がstorage_options={"User-Agent": ...}を渡してくる場合がある
    （元はfsspec経由でpd.read_csvがURLを直接開く際にヘッダーを渡すためのもの）。
    ここではrequests.get自体のheadersとして使うため、kwargsから取り出して
    pd.read_csvには渡さない（io.StringIOにはstorage_optionsを渡せないため）。"""
    storage_options = kwargs.pop("storage_options", None)
    headers = storage_options if isinstance(storage_options, dict) else None
    response = requests.get(url, timeout=20, headers=headers)
    response.raise_for_status()
    return pd.read_csv(io.StringIO(response.text), dtype=str, **kwargs)


@st.cache_data(ttl=15)
def read_campaign_rows():
    """集計用シートの全行をGAS経由で読み込む（15秒キャッシュ）。
    💡 gvizのCSVは空白行やフィルタで隠れた行を飛ばすため、並び順から行番号を求めると
    ずれて、承認時に別の申請を上書きしてしまう。GASから実際の行番号を受け取り、
    「行番号＝index + 2」が必ず成り立つようにindexを付ける。"""
    res = post_to_gas({"action": "READ_CAMPAIGN_ROWS"})
    if res.get("status") != "success":
        raise RuntimeError(res.get("message") or "集計用シートを読み込めませんでした。")
    df = pd.DataFrame(
        [r["values"] for r in res["rows"]],
        columns=res["header"],
        index=[r["row"] - 2 for r in res["rows"]],
        dtype=object,
    )
    return df.where(df != "")  # 空欄はCSV読み込みのときと同じくNaNにそろえる


def lookup_customer(cust_code):
    """顧客コードから、ログイン中ユーザーの拠点に対応する顧客マスターを検索し、
    顧客名・加盟店名・加盟店コードを返す。
    戻り値: {"store_name":..., "cust_name":..., "store_code":...} / 見つからなければ None
    （拠点が未ログイン・未設定・対応表に無い場合もNoneを返す）"""
    if not cust_code or not str(cust_code).strip():
        return None

    branch = st.session_state.get("user_branch", "")
    customer_master_csv = BRANCH_CUSTOMER_CSV.get(str(branch).strip())
    if not customer_master_csv:
        return None

    try:
        df_master = read_csv_cached(customer_master_csv, storage_options={"User-Agent": "Mozilla/5.0"})
    except Exception:
        return None

    matched = df_master[df_master.iloc[:, 1].astype(str).str.strip() == str(cust_code).strip()]
    if matched.empty:
        return None

    last_row = matched.iloc[-1]
    return {
        "store_name": str(last_row.iloc[0]) if pd.notna(last_row.iloc[0]) else "",
        "cust_name": str(last_row.iloc[2]) if pd.notna(last_row.iloc[2]) else "",
        "store_code": str(last_row.iloc[4]) if pd.notna(last_row.iloc[4]) else "",
    }
