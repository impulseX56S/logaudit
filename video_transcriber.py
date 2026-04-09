#!/usr/bin/env python3
"""
视频音频处理工具（支持超长视频）
功能：提取 MP4 文件的音轨，使用 Whisper 进行语音识别，输出包含语言和时间信息的文本
支持超长视频的分段处理和流式转录
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import shutil
from pathlib import Path
from typing import Optional, List, Dict, Any

import whisper
from tqdm import tqdm


def extract_audio(video_path: str, audio_path: str, segment_start: Optional[float] = None, 
                  segment_duration: Optional[float] = None) -> bool:
    """
    使用 ffmpeg 从视频中提取音频（支持分段提取）
    
    Args:
        video_path: 输入视频文件路径
        audio_path: 输出音频文件路径
        segment_start: 起始时间（秒），用于分段处理
        segment_duration: 持续时间（秒），用于分段处理
    
    Returns:
        bool: 提取是否成功
    """
    try:
        cmd = [
            'ffmpeg',
            '-i', video_path,
            '-vn',
            '-acodec', 'pcm_s16le',
            '-ar', '16000',
            '-ac', '1',
            '-y',
        ]
        
        if segment_start is not None:
            cmd.extend(['-ss', str(segment_start)])
        if segment_duration is not None:
            cmd.extend(['-t', str(segment_duration)])
        
        cmd.append(audio_path)
        
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        if result.returncode != 0:
            print(f"FFmpeg error: {result.stderr}")
            return False
        
        return True
    
    except FileNotFoundError:
        print("错误：未找到 ffmpeg，请确保已安装 ffmpeg")
        return False
    except Exception as e:
        print(f"提取音频时出错：{e}")
        return False


def get_video_duration(video_path: str) -> float:
    """获取视频时长（秒）"""
    try:
        cmd = [
            'ffprobe',
            '-v', 'error',
            '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1',
            video_path
        ]
        
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        if result.returncode != 0:
            raise Exception(f"ffprobe error: {result.stderr}")
        
        return float(result.stdout.strip())
    
    except Exception as e:
        print(f"获取视频时长时出错：{e}")
        raise


def transcribe_audio(audio_path: str, model: Any, language: str = None) -> dict:
    """使用 Whisper 进行语音识别"""
    options = {"word_timestamps": True}
    
    if language:
        options["language"] = language
    
    result = model.transcribe(audio_path, **options)
    return result


def transcribe_long_audio(video_path: str, model_size: str = "base", language: str = None,
                          segment_duration: int = 1800, verbose: bool = True) -> dict:
    """
    转录超长音频（分段处理）
    
    Args:
        video_path: 视频文件路径
        model_size: Whisper 模型大小
        language: 指定语言
        segment_duration: 每段时长（秒），默认 30 分钟
        verbose: 是否显示进度
    
    Returns:
        dict: 合并后的转录结果
    """
    print(f"加载 Whisper 模型 ({model_size})...")
    model = whisper.load_model(model_size)
    
    total_duration = get_video_duration(video_path)
    print(f"视频总时长：{total_duration:.2f} 秒 ({total_duration/60:.2f} 分钟)")
    
    num_segments = int(total_duration / segment_duration) + 1
    print(f"将分为 {num_segments} 段进行处理，每段最长 {segment_duration} 秒")
    
    temp_dir = tempfile.mkdtemp(prefix="whisper_segments_")
    
    try:
        all_segments = []
        detected_language = None
        
        if verbose:
            pbar = tqdm(total=num_segments, desc="处理进度")
        
        for i in range(num_segments):
            start_time = i * segment_duration
            remaining = total_duration - start_time
            actual_duration = min(segment_duration, remaining)
            
            if actual_duration <= 0:
                break
            
            segment_audio = os.path.join(temp_dir, f"segment_{i:04d}.wav")
            
            if verbose:
                print(f"\n处理第 {i+1}/{num_segments} 段 ({start_time:.1f}s - {start_time+actual_duration:.1f}s)")
            
            if not extract_audio(video_path, segment_audio, 
                               segment_start=start_time, 
                               segment_duration=actual_duration):
                print(f"警告：第 {i+1} 段音频提取失败，跳过")
                continue
            
            result = transcribe_audio(segment_audio, model, language)
            
            if detected_language is None:
                detected_language = result.get("language", "unknown")
            
            for segment in result.get("segments", []):
                segment["start"] += start_time
                segment["end"] += start_time
                
                if "words" in segment:
                    for word in segment["words"]:
                        word["start"] += start_time
                        word["end"] += start_time
                
                all_segments.append(segment)
            
            if os.path.exists(segment_audio):
                os.remove(segment_audio)
            
            if verbose:
                pbar.update(1)
        
        if verbose:
            pbar.close()
        
        all_segments.sort(key=lambda x: x["start"])
        
        final_result = {
            "text": " ".join(seg["text"].strip() for seg in all_segments),
            "segments": all_segments,
            "language": detected_language or "unknown"
        }
        
        return final_result
    
    finally:
        if os.path.exists(temp_dir):
            shutil.rmtree(temp_dir)


def format_timestamp(seconds: float) -> str:
    """将秒数转换为可读的时间格式 (HH:MM:SS.mmm)"""
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:06.3f}"
    else:
        return f"{minutes:02d}:{secs:06.3f}"


def output_results(result: dict, output_format: str, output_path: str, detected_language: str):
    """输出转录结果"""
    
    if output_format == "json":
        output_data = {"language": detected_language, "segments": []}
        
        for segment in result["segments"]:
            segment_data = {
                "start": format_timestamp(segment["start"]),
                "end": format_timestamp(segment["end"]),
                "start_seconds": segment["start"],
                "end_seconds": segment["end"],
                "text": segment["text"].strip()
            }
            
            if "words" in segment:
                segment_data["words"] = [
                    {"word": w["word"], "start": format_timestamp(w["start"]), "end": format_timestamp(w["end"])}
                    for w in segment["words"]
                ]
            
            output_data["segments"].append(segment_data)
        
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(output_data, f, ensure_ascii=False, indent=2)
    
    elif output_format == "srt":
        with open(output_path, 'w', encoding='utf-8') as f:
            for i, segment in enumerate(result["segments"], 1):
                start = format_timestamp(segment["start"]).replace('.', ',')
                end = format_timestamp(segment["end"]).replace('.', ',')
                text = segment["text"].strip()
                
                f.write(f"{i}\n{start} --> {end}\n{text}\n\n")
    
    elif output_format == "vtt":
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write("WEBVTT\n\n")
            for segment in result["segments"]:
                start = format_timestamp(segment["start"])
                end = format_timestamp(segment["end"])
                text = segment["text"].strip()
                f.write(f"{start} --> {end}\n{text}\n\n")
    
    else:  # text format
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(f"检测到的语言：{detected_language}\n{'=' * 50}\n\n")
            for segment in result["segments"]:
                start = format_timestamp(segment["start"])
                end = format_timestamp(segment["end"])
                text = segment["text"].strip()
                f.write(f"[{start} - {end}] {text}\n")
    
    print(f"结果已保存到：{output_path}")


def process_video(video_path: str, output_path: str = None, model_size: str = "base",
                  language: str = None, output_format: str = "text", keep_audio: bool = False,
                  chunk_duration: int = 1800):
    """
    处理视频文件的主函数（支持超长视频）
    
    Args:
        video_path: 输入视频文件路径
        output_path: 输出文件路径（可选）
        model_size: Whisper 模型大小
        language: 指定语言（可选）
        output_format: 输出格式
        keep_audio: 是否保留提取的音频文件
        chunk_duration: 分段时长（秒），用于超长视频，默认 30 分钟
    """
    
    if not os.path.exists(video_path):
        print(f"错误：文件不存在 - {video_path}")
        return False
    
    video_path = os.path.abspath(video_path)
    
    try:
        duration = get_video_duration(video_path)
        is_long_video = duration > chunk_duration
        
        if is_long_video:
            print(f"检测到超长视频 ({duration/60:.2f} 分钟)，将使用分段处理模式")
            print(f"每段时长：{chunk_duration} 秒 ({chunk_duration/60:.2f} 分钟)")
    except Exception as e:
        print(f"无法获取视频时长，将使用普通模式：{e}")
        is_long_video = False
    
    if not output_path:
        base_name = os.path.splitext(os.path.basename(video_path))[0]
        output_path = os.path.join(os.path.dirname(video_path) or ".", f"{base_name}_transcript.{output_format}")
    
    try:
        if is_long_video:
            result = transcribe_long_audio(
                video_path=video_path,
                model_size=model_size,
                language=language,
                segment_duration=chunk_duration
            )
        else:
            temp_dir = os.path.dirname(video_path) or "."
            temp_audio = os.path.join(temp_dir, f"temp_audio_{os.getpid()}.wav")
            
            try:
                print(f"正在从视频提取音频：{video_path}")
                if not extract_audio(video_path, temp_audio):
                    return False
                print("音频提取完成")
                
                print(f"加载 Whisper 模型 ({model_size})...")
                model = whisper.load_model(model_size)
                result = transcribe_audio(temp_audio, model, language)
            
            finally:
                if os.path.exists(temp_audio) and not keep_audio:
                    os.remove(temp_audio)
        
        detected_language = result.get("language", "unknown")
        print(f"\n检测到的语言：{detected_language}")
        
        output_results(result, output_format, output_path, detected_language)
        
        return True
    
    except Exception as e:
        print(f"处理过程中出错：{e}")
        import traceback
        traceback.print_exc()
        return False


def main():
    parser = argparse.ArgumentParser(
        description="视频音频处理工具 - 提取音轨并转为文本（支持超长视频）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例用法:
  %(prog)s video.mp4                          # 基本用法，输出文本格式
  %(prog)s video.mp4 -o output.json -f json   # 输出 JSON 格式
  %(prog)s video.mp4 -l zh -m small           # 指定中文，使用 small 模型
  %(prog)s video.mp4 -f srt -o subtitles.srt  # 输出 SRT 字幕格式
  %(prog)s long_video.mp4 --chunk-duration 900  # 超长视频，每段 15 分钟

注意：
  - 对于超过 30 分钟的超长视频，工具会自动启用分段处理模式
  - 可使用 --chunk-duration 参数调整分段时长（秒）
  - 分段处理会消耗更多时间，但可以避免内存不足问题
        """
    )
    
    parser.add_argument("video", help="输入的 MP4 视频文件路径")
    parser.add_argument("-o", "--output", help="输出文件路径（默认：与视频同目录下的_transcript 文件）")
    parser.add_argument("-f", "--format", choices=["text", "json", "srt", "vtt"], default="text",
                       help="输出格式：text(纯文本), json, srt(字幕), vtt(网页字幕) （默认：text）")
    parser.add_argument("-m", "--model", choices=["tiny", "base", "small", "medium", "large"], default="base",
                       help="Whisper 模型大小，越大越准确但越慢（默认：base）")
    parser.add_argument("-l", "--language", help="指定音频语言代码（如：zh, en, ja），不指定则自动检测")
    parser.add_argument("--keep-audio", action="store_true", help="保留提取的临时音频文件")
    parser.add_argument("--chunk-duration", type=int, default=1800,
                       help="超长视频分段时长（秒），默认 1800 秒（30 分钟）")
    
    args = parser.parse_args()
    
    success = process_video(
        video_path=args.video,
        output_path=args.output,
        model_size=args.model,
        language=args.language,
        output_format=args.format,
        keep_audio=args.keep_audio,
        chunk_duration=args.chunk_duration
    )
    
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
