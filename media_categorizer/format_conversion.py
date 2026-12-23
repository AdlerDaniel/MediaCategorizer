"""Category extensions: lossless MOV renaming and real HEIC-to-JPEG conversion."""
import os
from pathlib import Path
import shutil
import tempfile
import stat
from .image_io import HEIF_EXTENSIONS, pillow_photo
from .file_operations import (file_state,guarded_source,remove_open_source,
    rename_no_replace,perform_file_operation,PublishedMoveError)


def category_target(path):
    path=Path(path)
    return path.with_suffix('.jpg' if path.suffix.lower() in HEIF_EXTENSIONS else '.mp4') if path.suffix.lower() in HEIF_EXTENSIONS|{'.mov'} else path

def needs_conversion(source,target):
    source,target=Path(source),Path(target)
    return source.suffix.lower() in HEIF_EXTENSIONS and target.suffix.lower()==category_target(source).suffix.lower()

def convert(source,temporary):
    source,temporary=Path(source),Path(temporary)
    if source.suffix.lower() in HEIF_EXTENSIONS:
        photo=pillow_photo(source)
        photo.save(temporary,format='JPEG',quality=95,subsampling=0,
                   exif=photo.getexif().tobytes(),icc_profile=photo.info.get('icc_profile'))
        from PIL import Image
        with Image.open(temporary) as checked:
            checked.load()
            if checked.format!='JPEG' or checked.size!=photo.size:
                raise OSError('Не удалось проверить JPEG')
        return
    raise ValueError('Для MOV меняется только расширение; преобразование не требуется')

def perform_converted_operation(kind,source,target,progress=None,receipt=None,backup_dir=None):
    source,target=Path(source),Path(target)
    if kind not in ('rename','move','copy') or not needs_conversion(source,target):
        raise ValueError('Недопустимая операция преобразования')
    if source.is_symlink():
        raise OSError('Символическая ссылка не преобразуется. Исходный файл сохранён.')
    if os.path.lexists(target):
        raise FileExistsError(f'Файл уже существует: {target}')
    target.parent.mkdir(parents=True,exist_ok=True)
    descriptor,name=tempfile.mkstemp(prefix='.sorter-format-',suffix=target.suffix,dir=target.parent)
    os.close(descriptor)
    temporary=Path(name)
    backup=None
    removed=False
    try:
        with guarded_source(source):
            expected=file_state(source)
            if progress:progress(0,0)
            convert(source,temporary)
            if file_state(source)!=expected:
                raise OSError('Исходник изменился во время обработки')
        with guarded_source(source,removable=kind!='copy') as original:
            if file_state(source)!=expected:
                raise OSError('Исходник изменился. Результат не опубликован.')
            if kind!='copy':
                from .settings import app_config_dir
                directory=Path(backup_dir) if backup_dir else app_config_dir()/'format-originals'
                directory.mkdir(parents=True,exist_ok=True)
                descriptor,name=tempfile.mkstemp(prefix='original-',suffix=source.suffix,dir=directory)
                backup=Path(name)
                with os.fdopen(descriptor,'wb') as saved:
                    shutil.copyfileobj(original,saved,1024*1024)
                    saved.flush();os.fsync(saved.fileno())
                shutil.copystat(source,backup)
            shutil.copystat(source,temporary)
            with temporary.open('r+b') as saved:os.fsync(saved.fileno())
            if file_state(source)!=expected:
                raise OSError('Исходник изменился. Результат не опубликован.')
            rename_no_replace(temporary,target)
            if receipt is not None:
                receipt['result_state']=file_state(target)
                if backup:
                    receipt['original_backup']=backup
                    receipt['backup_state']=file_state(backup)
            if kind!='copy':
                try:
                    remove_open_source(original,source)
                    removed=True
                except OSError as exc:
                    raise PublishedMoveError(f'Результат сохранён: {target}. Исходник тоже оставлен: {source}') from exc
        if progress:progress(expected[2],expected[2])
        return target
    finally:
        if temporary.exists():
            temporary.chmod(temporary.stat().st_mode|stat.S_IWRITE)
            temporary.unlink()
        if backup and not removed:
            backup.chmod(backup.stat().st_mode|stat.S_IWRITE)
            backup.unlink(missing_ok=True)

def restore_converted(source,result,backup,result_state,backup_state):
    source,result,backup=Path(source),Path(result),Path(backup)
    if source.exists():
        raise FileExistsError(f'Исходный путь уже занят: {source}')
    with guarded_source(result,removable=True) as output,guarded_source(backup):
        if file_state(result)!=result_state or file_state(backup)!=backup_state:
            raise OSError('Результат или резервный оригинал изменён. Файлы сохранены.')
        perform_file_operation('copy',backup,source)
        remove_open_source(output,result)
    try:backup.unlink()
    except OSError:pass
    return source
