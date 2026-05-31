import subprocess
import asyncio
import os

async def run_claude(prompt: str, timeout: int = 120) -> str:
    """呼叫 claude -p 執行任務，回傳結果"""
    process = None
    try:
        process = await asyncio.create_subprocess_exec(
            'claude', '-p', prompt,
            '--output-format', 'text',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=os.environ.copy()
        )

        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=timeout
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()  # reap the zombie
            return f"⏰ 超時（{timeout}秒），已終止背景任務"

        if process.returncode == 0:
            result = stdout.decode('utf-8').strip()
            return result if result else "✅ 任務完成（無輸出）"
        else:
            error = stderr.decode('utf-8').strip()
            return f"❌ 執行失敗：{error[:500]}"

    except Exception as e:
        return f"❌ 錯誤：{str(e)}"
