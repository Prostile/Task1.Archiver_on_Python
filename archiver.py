import argparse
import bz2
import os
import sys
import tarfile
import tempfile
import time
import subprocess


CHUNK_SIZE = 1024 * 1024  # 1 МБ


def detect_algo(filename: str) -> str:
    """Определяем алгоритм по расширению файла."""
    name = filename.lower()
    if name.endswith(".bz2"):
        return "bz2"
    if name.endswith(".zst") or name.endswith(".zstd"):
        return "zstd"
    sys.exit(
        "Не удалось определить алгоритм по расширению.\n"
        "Ожидается .bz2 или .zst/.zstd."
    )


def print_progress(done: int, total: int, prefix: str = "") -> None:
    """Простой прогресс-бар вида [####------] 42%."""
    if total <= 0:
        return
    if done > total:
        done = total
    percent = int(done * 100 / total)
    bar_len = 30
    filled = int(bar_len * percent / 100)
    bar = "#" * filled + "-" * (bar_len - filled)
    msg = f"\r{prefix} [{bar}] {percent:3d}%"
    sys.stdout.write(msg)
    sys.stdout.flush()


def create_tar(src_path: str) -> str:
    """
    Создаём временный tar-архив из src_path (файл или директория)
    и возвращаем путь к нему.
    """
    src_path = os.path.abspath(src_path)
    tmp = tempfile.NamedTemporaryFile(suffix=".tar", delete=False)
    tmp_name = tmp.name
    tmp.close()

    base_name = os.path.basename(src_path.rstrip(os.sep)) or os.path.basename(src_path)

    with tarfile.open(tmp_name, "w") as tar:
        tar.add(src_path, arcname=base_name)

    return tmp_name


def compress_bz2(tar_path: str, archive_path: str, show_progress: bool) -> None:
    total = os.path.getsize(tar_path)
    done = 0

    archive_dir = os.path.dirname(os.path.abspath(archive_path))
    if archive_dir and not os.path.exists(archive_dir):
        os.makedirs(archive_dir, exist_ok=True)

    with open(tar_path, "rb") as f_in, bz2.open(archive_path, "wb") as f_out:
        while True:
            chunk = f_in.read(CHUNK_SIZE)
            if not chunk:
                break
            f_out.write(chunk)
            if show_progress:
                done += len(chunk)
                print_progress(done, total, prefix="bz2  сжатие")

    if show_progress:
        sys.stdout.write("\n")
        sys.stdout.flush()


def decompress_bz2(archive_path: str, out_dir: str, show_progress: bool) -> None:
    """
    Распаковка bz2: bz2 -> tar -> файлы.
    Для визуала — крутилка, без процента.
    """
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    tmp = tempfile.NamedTemporaryFile(suffix=".tar", delete=False)
    tmp_name = tmp.name
    tmp.close()

    spinner = "|/-\\"
    i = 0

    with bz2.open(archive_path, "rb") as f_in, open(tmp_name, "wb") as f_out:
        while True:
            chunk = f_in.read(CHUNK_SIZE)
            if not chunk:
                break
            f_out.write(chunk)
            if show_progress:
                sys.stdout.write("\rbz2  распаковка " + spinner[i % len(spinner)])
                sys.stdout.flush()
                i += 1

    if show_progress:
        sys.stdout.write("\n")
        sys.stdout.flush()

    with tarfile.open(tmp_name, "r") as tar:
        tar.extractall(out_dir)

    os.remove(tmp_name)


def compress_zstd(tar_path: str, archive_path: str, show_progress: bool) -> None:
    total = os.path.getsize(tar_path)
    done = 0

    archive_dir = os.path.dirname(os.path.abspath(archive_path))
    if archive_dir and not os.path.exists(archive_dir):
        os.makedirs(archive_dir, exist_ok=True)

    try:
        proc = subprocess.Popen(
            ["zstd", "-q", "-f", "-o", archive_path],
            stdin=subprocess.PIPE,
        )
    except FileNotFoundError:
        sys.exit(
            "Не удалось запустить 'zstd'. Установите утилиту zstd или используйте .bz2."
        )

    try:
        assert proc.stdin is not None
        with open(tar_path, "rb") as f_in:
            while True:
                chunk = f_in.read(CHUNK_SIZE)
                if not chunk:
                    break
                proc.stdin.write(chunk)
                if show_progress:
                    done += len(chunk)
                    print_progress(done, total, prefix="zstd сжатие")
        proc.stdin.close()
        ret = proc.wait()
        if ret != 0:
            sys.exit(f"zstd завершился с кодом {ret}.")
    finally:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()

    if show_progress:
        sys.stdout.write("\n")
        sys.stdout.flush()


def decompress_zstd(archive_path: str, out_dir: str, show_progress: bool) -> None:
    """
    Распаковка zstd: zstd -> tar -> файлы.
    Декомпрессия через внешнюю утилиту в временный .tar,
    потом распаковка tarfile'ом. Для визуала — крутилка.
    """
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    tmp = tempfile.NamedTemporaryFile(suffix=".tar", delete=False)
    tmp_name = tmp.name
    tmp.close()

    try:
        proc = subprocess.Popen(
            ["zstd", "-d", "-q", archive_path, "-f", "-o", tmp_name],
        )
    except FileNotFoundError:
        sys.exit(
            "Не удалось запустить 'zstd'. Установите утилиту zstd или используйте .bz2."
        )

    if show_progress:
        spinner = "|/-\\"
        i = 0
        while proc.poll() is None:
            sys.stdout.write("\rzstd распаковка " + spinner[i % len(spinner)])
            sys.stdout.flush()
            i += 1
            time.sleep(0.1)
        sys.stdout.write("\n")
        sys.stdout.flush()
    else:
        proc.wait()

    if proc.returncode != 0:
        sys.exit(f"zstd завершился с кодом {proc.returncode}.")

    with tarfile.open(tmp_name, "r") as tar:
        tar.extractall(out_dir)

    os.remove(tmp_name)


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Простой консольный архиватор/распаковщик.\n"
            "Всегда упаковывает данные в tar, а затем сжимает bz2 или zstd."
        )
    )
    parser.add_argument(
        "mode",
        choices=["c", "x", "compress", "decompress"],
        help="c/ compress — сжать, x/ decompress — распаковать",
    )
    parser.add_argument(
        "src",
        help=(
            "Источник: файл или директория для сжатия, "
            "либо архив (.bz2/.zst/.zstd) для распаковки."
        ),
    )
    parser.add_argument(
        "dst",
        help=(
            "Цель: файл-архив (.bz2/.zst/.zstd) для сжатия "
            "или директория для распаковки."
        ),
    )
    parser.add_argument(
        "-b",
        "--benchmark",
        action="store_true",
        help="показать время выполнения операции",
    )
    parser.add_argument(
        "--no-progress",
        action="store_true",
        help="отключить анимацию прогресс-бара/крутилки",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    mode = args.mode
    src = args.src
    dst = args.dst
    show_progress = not args.no_progress

    if mode in ("c", "compress"):
        algo = detect_algo(dst)
        start = time.perf_counter()
        tar_path = create_tar(src)
        try:
            if algo == "bz2":
                compress_bz2(tar_path, dst, show_progress)
            else:
                compress_zstd(tar_path, dst, show_progress)
        finally:
            if os.path.exists(tar_path):
                os.remove(tar_path)
        elapsed = time.perf_counter() - start
    else:
        algo = detect_algo(src)
        start = time.perf_counter()
        if algo == "bz2":
            decompress_bz2(src, dst, show_progress)
        else:
            decompress_zstd(src, dst, show_progress)
        elapsed = time.perf_counter() - start

    if args.benchmark:
        print(f"Время выполнения: {elapsed:.3f} с.")


if __name__ == "__main__":
    main()
