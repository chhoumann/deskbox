class Deskbox < Formula
  desc "Private Linux desktops for coding agents to test GUI apps in"
  homepage "https://github.com/chhoumann/deskbox"
  license "MIT"

  on_macos do
    on_arm do
      url "https://github.com/chhoumann/deskbox/releases/download/vVERSION/deskbox-Darwin-arm64.tar.gz"
      sha256 "deskbox-Darwin-arm64.tar.gz"
    end
    on_intel do
      url "https://github.com/chhoumann/deskbox/releases/download/vVERSION/deskbox-Darwin-x86_64.tar.gz"
      sha256 "deskbox-Darwin-x86_64.tar.gz"
    end
  end
  on_linux do
    on_arm do
      url "https://github.com/chhoumann/deskbox/releases/download/vVERSION/deskbox-Linux-aarch64.tar.gz"
      sha256 "deskbox-Linux-aarch64.tar.gz"
    end
    on_intel do
      url "https://github.com/chhoumann/deskbox/releases/download/vVERSION/deskbox-Linux-x86_64.tar.gz"
      sha256 "deskbox-Linux-x86_64.tar.gz"
    end
  end

  def install
    bin.install "deskbox"
  end

  def caveats
    <<~EOS
      deskbox needs Docker 25 or newer, which Homebrew has not installed with it:
        https://docs.docker.com/get-started/get-docker/
      On macOS, desktops are tried only on Apple Silicon with OrbStack so far.
    EOS
  end

  test do
    assert_equal "#{version}\n", shell_output("#{bin}/deskbox --version")
    assert_match '"name":"up"', pipe_output("#{bin}/deskbox mcp", '{"id": 1, "method": "tools/list"}')
  end
end
