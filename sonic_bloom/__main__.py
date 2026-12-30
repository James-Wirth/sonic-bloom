import argparse
import tomllib


def main() -> None:
    parser = argparse.ArgumentParser(prog="sonic-bloom", description="Control Music.app from the terminal.")
    parser.add_argument("--private", action="store_true", help="Disable learning and local play logging")
    args = parser.parse_args()

    try:
        from AppKit import NSApplication, NSApplicationActivationPolicyProhibited
        NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyProhibited)
    except ImportError:
        pass

    from dotenv import load_dotenv
    load_dotenv()

    from sonic_bloom.app import SonicBloom
    try:
        app = SonicBloom()
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SystemExit(f"Could not load ~/.sonic-bloom/config.toml: {exc}") from None
    try:
        app.run(private=args.private)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
