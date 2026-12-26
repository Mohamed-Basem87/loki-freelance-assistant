import asyncio
from app.infra.timeouts import SHUTDOWN_TIMEOUT_SECONDS
from app.wiring.composition import compose
from app.wiring.workers import default_registry
from app.wiring.startup import default_startup_steps

async def run():
    runtime = compose()
    steps = default_startup_steps(runtime)
    try:
        for step in steps:
            await step()
        registry = default_registry(runtime)
        await registry.run()
    finally:
        # A dead external backend must never pin PID 1 forever in cleanup:
        # Docker cannot restart an unhealthy container whose main task
        # never exits. Bound the whole shutdown sequence as a last resort.
        try:
            await asyncio.wait_for(runtime.shutdown(), timeout=SHUTDOWN_TIMEOUT_SECONDS)
        except TimeoutError:
            print(
                f"[SHUTDOWN] runtime.shutdown timed out after "
                f"{SHUTDOWN_TIMEOUT_SECONDS}s; exiting",
                flush=True,
            )

def main(): asyncio.run(run())
