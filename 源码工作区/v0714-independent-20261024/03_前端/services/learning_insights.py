"""学生智能分析只读请求；失败不以本地推断冒充服务端统计。"""
from learning.assignment_client import AssignmentClient, AssignmentClientError
from workflows.assignment_sync import default_base_url


def fetch_insights(context, *, base_url=None):
    name=str(context.get("student_name") or "").strip()
    school=str(context.get("school_name") or "").strip()
    if not name or not school:
        raise ValueError("请先在学习总览填写并保存姓名和学校。")
    client=AssignmentClient(base_url or default_base_url(),name,school_name=school,timeout=12)
    if not client.base_url:
        raise ValueError("尚未配置作业服务地址，请联系老师。")
    payload=client._get("/api/assignments/insights/")
    data=payload.get("data")
    if not payload.get("ok") or not isinstance(data,dict) or not isinstance(data.get("tasks"),list):
        raise ValueError("分析服务尚未就绪，请稍后刷新。")
    return data
