"""Run the laptop daemon, its SSH byte bridge, or a project-specific MCP proxy."""
import argparse
import asyncio
import signal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    daemon = sub.add_parser("daemon")
    daemon.add_argument("--config", required=True)
    daemon.add_argument("--state", required=True)
    daemon.add_argument("--socket", required=True)
    bridge = sub.add_parser("bridge")
    bridge.add_argument("--socket", required=True)
    mcp = sub.add_parser("mcp")
    mcp.add_argument("--config", required=True)
    args = parser.parse_args()
    if args.mode == "daemon":
        from .daemon import NodeDaemon

        async def serve():
            node = NodeDaemon(args.config, args.state)
            task = asyncio.create_task(node.serve(args.socket))
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, task.cancel)
            try:
                await task
            except asyncio.CancelledError:
                pass
        asyncio.run(serve())
    elif args.mode == "bridge":
        from .proxy import bridge
        asyncio.run(bridge(args.socket))
    else:
        from .proxy import NodeConnection, build_mcp
        build_mcp(NodeConnection(args.config)).run()


if __name__ == "__main__":
    main()
